# SPDX-License-Identifier: BSD-3-Clause
"""Verify a captured floating spill survives its owner's rollback."""

import re

from check_prefix import (
    check_pair_squash,
    check_readback,
)
from check_retain_squash import check_retained_write
from prefix_trace import (
    ordered,
    require,
)
from save_capture import (
    check_capture_permit,
    check_save_data,
)


def check_early_restore(
    events, inject, hold, branch, cancel, b_map, retained, require_forward
):
    one, pc, retired = events.one, events.pc, events.retired
    save, owner, owner_pc, held, generation = inject.groups()
    slot, caller = pc("save_address"), pc("caller_value")
    retain, sent, complete = retained
    capture = one(
        rf"FPR save-capture tid=0 sn={save} sq={retain[1]} data={caller}\b"
    )
    moved = one(
        rf"FPR save-resident tid=0 sn={save} owner={owner} arch=8 "
        rf"phys={held} gen={generation} addr={slot}\b"
    )
    check_capture_permit(events, "FPR", save, moved)
    permit = one(
        rf"FPR borrow-release tid=0 save={save} owner={owner} operands_ready=1\b"
    )
    issue = one(rf"FPR borrow-issue tid=0 owner={owner} phys={held}\b")
    write = one(
        rf"Execute: Processing PC \({owner_pc}=>\S+, \[tid:0\] \[sn:{owner}\]\.\n"
        rf"(?:[^\n]*RegFile: Access to float register \d+ has data 0x3ff0000000000000\n){{2}}"
        rf"[^\n]*RegFile: Setting float register {held} to 0x4000000000000000\b"
    )
    redirect = one(
        rf"\[sn:{branch[1]}\] Execute: Redirecting fetch to PC: "
        rf"\({pc('branch')}=>{pc('check_callee')}\)"
    )
    ordered(inject, capture, moved, permit, issue, write, redirect, branch)
    freed = one(
        rf"FPR save-free tid=0 sn={save} phys={held} gen={generation}\b"
    )
    moves = re.compile(rf"(Enqueue|Dequeue) float P{held}\b").finditer(
        events.text, hold.end()
    )
    returned = next(moves, None)
    require(returned and returned[1] == "Enqueue", "Lost FP rollback credit")
    ordered(cancel, freed, returned)
    reuse = next(moves, None)
    require(reuse is None or reuse[1] == "Dequeue", "Duplicate FP return")

    leave = retired("leave")
    handoff = one(
        rf"FPR leave-slot tid=0 sn={leave[1]} arch=8 old={b_map} addr={slot}\b"
    )
    release = one(
        rf"FPR leave-slot-retire tid=0 sn={leave[1]} arch=8 old={b_map}\n"
        rf"[^\n]*Enqueue float P{b_map}\b"
    )
    ordered(branch, handoff, leave, release)
    load = one(
        rf"FPR load-inject tid=0 sn=(\d+) owner=(\d+) pc={pc('first_read')} "
        rf"arch=8 new=(\d+) addr={slot}\b"
    )
    sn, first, restored = load.groups()
    guest = retired("first_read", f"({first})")
    require(
        int(sn) + 1 == int(first)
        and events.rob_prefixes == [save, sn]
        and events.text.count("FPR load-inject ") == 1,
        "Expected one FP LOAD after rollback",
    )
    consumer = one(
        rf"FPR load-consumer tid=0 sn={first} src=0 phys={restored} ready=[01]\b"
    )
    result = one(
        rf"FPR load-result tid=0 sn={sn} phys={restored} addr={slot} value={caller}\b"
    )
    loaded = one(
        rf"FPR load-retire tid=0 sn={sn} owner={first} arch=8 phys={restored} addr={slot}\b"
    )
    ordered(handoff, load, result, loaded, guest)
    ordered(load, consumer, guest)
    if require_forward or re.search(
        rf"FPR save-forward tid=0 \S+ load={sn}\b", events.text
    ):
        backup = one(
            rf"FPR load-backup tid=0 sn={sn} save={save} addr={slot}\b"
        )
        forward = one(
            rf"FPR save-forward tid=0 save={save} load={sn} sq={retain[1]} "
            rf"va={slot} pa={slot} data={caller} retained=1 sent=([01])\b"
        )
        ordered(retain, backup, forward, complete)
        ordered(forward, result)
        if require_forward:
            require(forward[1] == "0", "Expected an unsent FP SAVE")
            ordered(result, sent)
        require(
            not re.search(rf"PRF send tid=0 sn={sn}\b", events.text),
            "Forwarded FP LOAD also read memory",
        )
    else:
        sent = one(
            rf"PRF send tid=0 sn={sn} pc={pc('first_read')} addr={slot} size=8\b"
        )
        reply = one(
            rf"PRF response tid=0 sn={sn} pc={pc('first_read')} addr={slot} size=8\b"
        )
        ordered(complete, sent, reply, result)
    return restored, guest


def check_fpr_save_squash(events, *, forward=False):
    one, pc, retired = events.one, events.pc, events.retired
    arch = events.symbols["prefix_arch"]
    slot, caller = pc("save_address"), pc("caller_value")
    require(
        arch == 8
        and int(slot, 16) == events.symbols["context_frame"] + 256 + 8 * arch,
        "Unexpected protected FP register or trusted slot",
    )
    inject = one(
        r"FPR save-inject tid=0 sn=(\d+) owner=(\d+) pc=(0x[\da-f]+) "
        r"phys=(\d+) gen=(\d+) need=1 free=0\b"
    )
    save, owner, owner_pc, held, generation = inject.groups()
    require(
        events.symbols["untrusted_start"]
        <= events.symbols["prefix_writes"]
        <= int(owner_pc, 16)
        < events.symbols["prefix_writes_end"]
        <= events.symbols["untrusted_end"]
        and int(owner) == int(save) + 1,
        "Expected the SAVE for B's wrong-path pressure write",
    )
    require(
        not re.search(r"PRF (?:load|save)-inject ", events.text),
        "Unexpected additional prefix in the save-squash guest",
    )
    require(retired("protect")[1] == generation, "Wrong protection generation")
    protect = one(
        rf"FPR protect tid=0 sn={generation} arch={arch} phys={held}\b"
    )
    b_sn = retired("callee_write")[1]
    b_map = one(
        rf"FPR rename tid=0 sn={b_sn} pc={pc('callee_write')} arch={arch} "
        rf"old={held} new=(\d+)\b"
    )[1]
    require(b_map != held, "B must allocate a different mapping for fs0")
    hold = one(rf"FPR hold tid=0 sn={b_sn} arch={arch} phys={held}\b")
    borrow_arch = events.symbols["prefix_pressure_reg"]
    borrow = one(
        rf"FPR borrow tid=0 sn={owner} pc={owner_pc} arch={borrow_arch} "
        rf"old=(\d+) new={held} gen={generation}\b"
    )
    dest_before = borrow[1]
    require(dest_before != held, "Borrow did not replace the owner's mapping")
    ready = one(rf"FPR borrow-wait tid=0 owner={owner} operands_ready=1\b")
    # The speculative owner rolls back; captured authorized spill bits persist.
    sq = check_save_data(
        events, "FPR", save, held, owner_pc, int(slot, 0), int(caller, 0)
    )
    rob = [
        one(
            rf"\[tid:0\] \[sn:{sn}\] Inserting PC \({owner_pc}=>\S+ into ROB\."
        )
        for sn in (save, owner)
    ]
    branch = one(
        rf"\[tid:0\] Squashing due to branch mispred PC:{pc('branch')} \[sn:(\d+)\]"
    )
    require(branch[1] == retired("branch")[1], "Wrong branch instance")
    ordered(protect, hold, inject, borrow, ready, branch)
    ordered(inject, *rob, branch)
    ordered(inject, sq, branch)
    check_pair_squash(events, branch, owner_pc, save, owner)
    retained = check_retained_write(events, "FPR", save, slot, caller, branch)
    require(
        not re.search(rf"FPR save-retire tid=0 sn={save}\b", events.text),
        "Wrong-path SAVE retired",
    )
    undo = one(
        rf"FPR borrow-undo tid=0 sn={owner} arch={borrow_arch} phys={held} "
        rf"restored={dest_before} gen={generation}\b"
    )
    cancel = one(
        rf"FPR save-cancel tid=0 sn={save} owner={owner} phys={held} "
        rf"gen={generation} boundary={branch[1]}\b"
    )
    leave = retired("leave")
    ordered(branch, undo, cancel)
    if (
        forward
        or events.require_capture
        or "FPR save-resident " in events.text
    ):
        restored, first = check_early_restore(
            events, inject, hold, branch, cancel, b_map, retained, forward
        )
    else:
        first = retired("first_read")
        # Archived retirement-gated traces never overwrote the held FPR.
        require(
            events.rob_prefixes == [save]
            and not re.search(
                rf"Issuing instruction PC \S+ \[sn:{owner}\]|"
                rf"FPR borrow-issue tid=0 owner={owner}\b|"
                rf"FPR borrow-release tid=0 save={save}\b|FPR load-inject ",
                events.text,
            ),
            "Archived owner issued or unexpectedly needed a LOAD",
        )
        release = one(
            rf"FPR release tid=0 sn={leave[1]} arch={arch} phys={held}\n"
            rf"[^\n]*Enqueue float P{b_map}\b"
        )
        ordered(cancel, release)
        fifo = re.compile(rf"(?:Enqueue|Dequeue) float P{held}\b")
        require(
            not fifo.search(
                events.text, hold.end(), max(release.end(), first.end())
            ),
            f"The caller's live FP P{held} crossed the free list",
        )
        restored = held
    for label, reg, value in (
        ("check_callee", b_map, pc("callee_value")),
        ("first_read", restored, caller),
    ):
        sn = first[1] if label == "first_read" else retired(label)[1]
        one(
            rf"Execute: Processing PC \({pc(label)}=>\S+, \[tid:0\] \[sn:{sn}\]\.\n"
            rf"[^\n]*RegFile: Access to float register {reg} has data {value}\n"
            rf"[^\n]*RegFile: Setting int register \d+ to {value}\b"
        )
    # An ordinary store could write the expected value and escape readback.
    # The trusted initializer is the only guest store allowed at this slot.
    slot_writers = re.findall(
        rf"D-Cache: Writing back store idx:\d+ PC:\S+ to Addr:{slot}, "
        rf"data:\S+ \[sn:(\d+)\]",
        events.text,
    )
    guest_writers = {
        sn for sn in slot_writers if int(sn) % events.fetch_stride == 0
    }
    require(
        guest_writers == {retired("init_slot")[1]},
        f"Unexpected ordinary store writing protected slot {slot}: "
        f"{sorted(guest_writers)}",
    )
    require(
        slot_writers.count(save) == 1,
        "The retained floating SAVE did not write its slot exactly once",
    )
    check_readback(events, "slot", slot, caller)
    ordered(
        retired("check_callee"),
        leave,
        first,
        retired("verify_slot"),
        retired("pass"),
    )
    print(
        f"Branch {branch[1]} squashed SAVE {save} and borrower {owner}. "
        f"B kept FP P{b_map}; A recovered {caller} on FP P{restored}. "
        f"The retained SAVE wrote {caller} to its trusted slot once."
    )
