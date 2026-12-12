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
from save_capture import check_save_data


def check_fpr_save_squash(events):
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
        and events.rob_prefixes == [save]
        and int(owner) == int(save) + 1,
        "Expected just the SAVE for B's wrong-path pressure write",
    )
    require(
        not re.search(
            r"(?:FPR|PRF) load-inject |PRF save-inject ", events.text
        ),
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
    check_retained_write(events, "FPR", save, slot, caller, branch)
    require(
        not re.search(
            rf"Issuing instruction PC \S+ \[sn:{owner}\]|"
            rf"FPR borrow-issue tid=0 owner={owner}\b|"
            rf"FPR (?:save-retire|save-resident) tid=0 sn={save}\b|"
            rf"FPR borrow-release tid=0 save={save}\b",
            events.text,
        ),
        "Wrong-path SAVE retired or the borrower issued",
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
    release = one(
        rf"FPR release tid=0 sn={leave[1]} arch={arch} phys={held}\n"
        rf"[^\n]*Enqueue float P{b_map}\b"
    )
    ordered(branch, undo, cancel, release)
    # P is returned as an A mapping, not freed as the borrower's destination.
    fifo = re.compile(rf"(?:Enqueue|Dequeue) float P{held}\b")
    first = retired("first_read")
    require(
        not fifo.search(
            events.text, hold.end(), max(release.end(), first.end())
        ),
        f"The caller's live FP P{held} crossed the free list",
    )
    for label, reg, value in (
        ("check_callee", b_map, pc("callee_value")),
        ("first_read", held, caller),
    ):
        sn = retired(label)[1]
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
        f"B kept FP P{b_map}; LEAVE restored A's {caller} on FP P{held}. "
        f"The retained SAVE wrote {caller} to its trusted slot once."
    )
