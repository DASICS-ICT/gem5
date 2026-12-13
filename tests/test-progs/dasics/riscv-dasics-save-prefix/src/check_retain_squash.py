# SPDX-License-Identifier: BSD-3-Clause
"""Verify authorized SAVE data survives its speculative owner's squash."""

import re

from check_prefix import (
    check_pair_squash,
    check_readback,
    load_allocation,
    store_data,
)
from prefix_trace import (
    ordered,
    require,
)
from save_capture import (
    SaveExecutions,
    check_capture_permit,
)


def check_retained_write(events, bank, save, slot, bits, branch):
    """Join retention, one accepted write, and completion by SAVE and SQ."""
    retain = events.one(
        rf"{bank} save-retain tid=0 sn={save} sq=(\d+) translated=([01])\b"
    )
    sent = events.one(
        rf"{bank} save-send tid=0 sn={save} sq={retain[1]} "
        rf"addr={slot} data={bits} retained=1\b"
    )
    complete = events.one(
        rf"{bank} save-complete tid=0 sn={save} sq={retain[1]} retained=1\b"
    )
    for operation in ("send", "complete"):
        require(
            len(
                re.findall(
                    rf"{bank} save-{operation} tid=0 sn={save}\b", events.text
                )
            )
            == 1,
            f"Retained SAVE {save} has multiple {operation} events",
        )
    ordered(branch, retain, sent, complete)
    return retain, sent, complete


def check_guard_stores(events, save, owner, branch, captured):
    """Verify ordinary stores surrounding the SAVE never modify memory."""
    text = events.text
    one, pc, retired = events.one, events.pc, events.retired
    store_sns = []
    for label in ("before", "after"):
        store_pc = pc(f"wrong_{label}")
        sn = one(
            rf"\[tid:0\] \[sn:(\d+)\] Inserting PC "
            rf"\({store_pc}=>\S+ into ROB\."
        )[1]
        store_sns.append(int(sn))
        if label == "before" or captured:
            written = store_data(
                events,
                store_pc,
                sn,
                r"\d+",
                pc("wrong_value"),
                pc(f"{label}_address"),
            )
            ordered(written, branch)
        squashed = one(
            rf"Store Instruction PC \({store_pc}=>\S+ squashed, "
            rf"idx:\d+ \[sn:{sn}\]"
        )
        ordered(branch, squashed)
        require(
            not re.search(rf"PRF retire tid=0 sn={sn}\b", text)
            and not re.search(
                rf"D-Cache: Writing back store [^\n]*\[sn:{sn}\]", text
            ),
            f"Wrong-path ordinary store {sn} retired or wrote memory",
        )
    require(
        store_sns[0] < int(save) < int(owner) < store_sns[1],
        "Ordinary stores did not surround the retained SAVE",
    )

    for label in ("before", "after"):
        writers = re.findall(
            rf"D-Cache: Writing back store idx:\d+ PC:\S+ "
            rf"to Addr:{pc(f'{label}_address')}, data:\S+ \[sn:(\d+)\]",
            text,
        )
        require(
            writers == [retired(f"init_{label}")[1]],
            f"Squashed ordinary stores modified the {label} target: {writers}",
        )


def check_retain_squash(events, case):
    captured = case != "retain-before-capture"
    overwritten = case == "retain-after-write"
    text, symbols = events.text, events.symbols
    one, pc, retired = events.one, events.pc, events.retired
    slot, caller = pc("save_address"), pc("caller_value")
    require(
        symbols["prefix_arch"] == 8
        and symbols["prefix_caller_value"] == 0x401
        and symbols["prefix_callee_value"] == 0x101,
        "Expected the directed s0 caller/callee values",
    )
    inject = one(
        r"PRF save-inject tid=0 sn=(\d+) owner=(\d+) pc=(0x[\da-f]+) "
        r"phys=(\d+) gen=(\d+) need=1 free=0\b"
    )
    save, owner, owner_pc, held, generation = inject.groups()
    require(
        symbols["prefix_writes"]
        <= int(owner_pc, 0)
        < symbols["prefix_writes_end"]
        and held == "47"
        and int(owner_pc, 0) == symbols["prefix_expected_borrower"],
        "Expected a wrong-path pressure writer borrowing s0/P47",
    )
    protect = one(rf"PRF protect tid=0 sn={generation} arch=8 phys={held}\b")
    require(retired("protect")[1] == generation, "Wrong generation")
    b_sn = retired("callee_write")[1]
    b_map = one(
        rf"PRF rename tid=0 sn={b_sn} pc={pc('callee_write')} arch=8 "
        rf"old={held} new=(\d+)\b"
    )[1]
    hold = one(rf"PRF hold tid=0 sn={b_sn} arch=8 phys={held}\b")
    borrow = one(
        rf"PRF borrow tid=0 sn={owner} pc={owner_pc} arch=7 "
        rf"old=(\d+) new={held} gen={generation}\b"
    )
    allocated = one(
        rf"Inserting store PC \({owner_pc}=>\S+, idx:(\d+) \[sn:{save}\]"
    )
    sq_index = int(allocated[1]) + 1
    branch_sn = retired("branch")[1]
    redirect = one(
        rf"\[sn:{branch_sn}\] Execute: Redirecting fetch to PC: "
        rf"\({pc('branch')}=>{pc('check_callee')}\)"
    )
    times = {"sq_alloc": allocated, "redirect": redirect}
    branch = one(
        rf"\[tid:0\] Squashing due to branch mispred PC:{pc('branch')} "
        r"\[sn:(\d+)\]"
    )
    require(branch[1] == retired("branch")[1], "Wrong branch instance")
    ordered(protect, hold, inject, borrow, redirect, branch)
    ordered(inject, allocated, branch)
    check_pair_squash(events, branch, owner_pc, save, owner)
    undo = one(
        rf"PRF borrow-undo tid=0 sn={owner} arch=7 phys={held} "
        rf"restored={borrow[1]} gen={generation}\b"
    )
    cancel = one(
        rf"PRF save-cancel tid=0 sn={save} owner={owner} phys={held} "
        rf"gen={generation} boundary={branch[1]}\b"
    )
    ordered(branch, undo, cancel)
    writes = list(
        re.compile(rf"RegFile: Setting int register {held} to (\S+)").finditer(
            text, borrow.end(), undo.start()
        )
    )
    if overwritten:
        issue = one(rf"PRF borrow-issue tid=0 owner={owner} phys={held}\b")
        actual = one(
            rf"Execute: Processing PC \({owner_pc}=>\S+, "
            rf"\[tid:0\] \[sn:{owner}\]\.\n"
            rf"[^\n]*RegFile: Setting int register {held} to (\S+)"
        )
        require(
            len(writes) == 1
            and writes[0].end() == actual.end()
            and int(actual[1], 0) != int(caller, 0),
            "Expected one distinct P47 write by the squashed owner",
        )
        ordered(issue, actual, redirect)
        times.update(issue=issue, owner_write=actual)
    else:
        require(not writes, "P47 changed during the borrower's lifetime")
        require(
            not re.search(rf"PRF borrow-issue tid=0 owner={owner}\b", text),
            "The blocked owner issued during or after squash",
        )
    if captured:
        capture = one(
            rf"PRF save-capture tid=0 sn={save} sq={sq_index} data={caller}\b"
        )
        resident = one(
            rf"PRF save-resident tid=0 sn={save} owner={owner} arch=8 "
            rf"phys={held} gen={generation} addr={slot}\b"
        )
        permit = one(
            rf"PRF borrow-release tid=0 save={save} owner={owner} "
            r"operands_ready=[01]\b"
        )
        ordered(capture, resident, permit, redirect)
        check_capture_permit(events, "PRF", save, resident)
        if overwritten:
            ordered(permit, issue)
        retain, sent, complete = check_retained_write(
            events, "PRF", save, slot, caller, branch
        )
        require(int(retain[1]) == sq_index, "Retained a different SQ entry")
        if overwritten:
            require(retain[2] == "0", "Expected an outstanding translation")
            translation = one(
                rf"save-retain-translation tid=0 sn={save} va={slot} fault=none\b"
            )
            ordered(retain, translation, sent)
        parsed = SaveExecutions()
        for line in text.splitlines():
            parsed.observe(line, {int(save)})
        parsed.check(
            int(save),
            "PRF",
            int(held),
            int(owner_pc, 0),
            (int(slot, 0), int(caller, 0)),
            expected_pa=int(slot, 0),
        )
        freed = one(
            rf"PRF save-free tid=0 sn={save} phys={held} gen={generation}\b"
        )
        moves = re.compile(rf"(Enqueue|Dequeue) integer P{held}\b").finditer(
            text, hold.end()
        )
        returned = next(moves, None)
        require(returned and returned[1] == "Enqueue", "P47 was never freed")
        ordered(cancel, freed, returned)
        reused = next(moves, None)
        require(reused is None or reused[1] == "Dequeue", "P47 freed twice")
        times.update(
            capture=capture,
            permit=permit,
            store_send=sent,
            store_complete=complete,
        )
    else:
        discard = one(
            rf"PRF save-discard tid=0 sn={save} sq={sq_index} captured=0\b"
        )
        ordered(allocated, redirect, discard)
        times["discard"] = discard
        require(
            not re.search(
                rf"PRF save-(?:capture|reuse|resident|sq|retain|send|complete|"
                rf"free) tid=0 sn={save}\b|PRF borrow-release tid=0 "
                rf"save={save}\b|PRF borrow-issue tid=0 owner={owner}\b",
                text,
            ),
            "Uncaptured SAVE authorized a write, permit or source switch",
        )

    check_guard_stores(events, save, owner, branch, captured)

    leave = retired("leave")
    expected_slot = caller if captured else pc("slot_sentinel")
    if captured:
        leave_slot = one(
            rf"PRF leave-slot tid=0 sn={leave[1]} arch=8 old={b_map} "
            rf"addr={slot}\b"
        )
        allocation, _ = load_allocation(events, "first_read")
        load, first, restored, _ = allocation.groups()
        source = one(
            rf"PRF load-consumer tid=0 sn={first} src=0 phys={restored} "
            r"ready=[01]\b"
        )
        result = one(
            rf"PRF load-result tid=0 sn={load} phys={restored} "
            rf"addr={slot} value={caller}\b"
        )
        load_retired = one(
            rf"PRF load-retire tid=0 sn={load} owner={first} arch=8 "
            rf"phys={restored} addr={slot}\b"
        )
        ordered(resident, leave_slot, allocation, result, load_retired)
        ordered(allocation, source)
        # The two paths exercise forwarding on opposite sides of the cache
        # request. Historical s0-only traces used a different event name.
        forward_pattern = (
            rf"PRF (?:save|s0)-forward tid=0 save={save} load={load} "
            rf"sq={sq_index} va={slot} pa={slot} data={caller} "
            r"retained=1 sent=([01])\b"
        )
        if (
            events.require_capture
            or overwritten
            or re.search(forward_pattern, text)
        ):
            forward = one(forward_pattern)
            ordered(retain, forward, complete)
            ordered(forward, result)
            backup = one(
                rf"PRF load-backup tid=0 sn={load} save={save} addr={slot}\b"
            )
            ordered(leave_slot, backup, forward)
            if events.require_capture:
                require(
                    int(forward[1]) == int(overwritten),
                    "Expected both pre-send and in-flight forwarding coverage",
                )
            if forward[1] == "1":
                ordered(sent, forward)
            else:
                ordered(forward, sent)
            if overwritten:
                ordered(leave, complete)
            require(
                not re.search(rf"PRF send tid=0 sn={load}\b", text),
                "Forwarded LOAD also issued a cache read",
            )
            times["forward"] = forward
        else:
            cache = one(
                rf"PRF send tid=0 sn={load} pc={pc('first_read')} "
                rf"addr={slot} size=8\b"
            )
            response = one(
                rf"PRF response tid=0 sn={load} pc={pc('first_read')} "
                rf"addr={slot} size=8\b"
            )
            ordered(complete, cache, response, result)
            times["cache_read"] = cache
        times.update(
            leave_rename=leave_slot, leave_retire=leave, load_result=result
        )
        require(events.rob_prefixes == [save, load], "Unexpected prefixes")
        first_retire = retired("first_read", first)
    else:
        release = one(
            rf"PRF release tid=0 sn={leave[1]} arch=8 phys={held}\n"
            rf"[^\n]*Enqueue integer P{b_map}\b"
        )
        first_retire = retired("first_read")
        first, restored = first_retire[1], held
        require(
            not re.search(
                rf"(?:Enqueue|Dequeue) integer P{held}\b|"
                rf"RegFile: Setting int register {held} to ",
                text[hold.end() : first_retire.start()],
            ),
            "Original P47 was freed or overwritten before its first read",
        )
        ordered(cancel, leave, release)
        lookup = one(
            rf"Processing instruction \[sn:{first}\] with PC "
            rf"\({pc('first_read')}=>[^\n]+\n[^\n]*"
            rf"Looking up integer arch reg 8, got phys reg {held} \(integer\)"
        )
        ordered(cancel, lookup, first_retire)
        require(events.rob_prefixes == [save], "Unexpected recovery prefix")

    for label, phys, value, sn in (
        (
            "verify_callee",
            b_map,
            pc("callee_value"),
            retired("verify_callee")[1],
        ),
        ("first_read", restored, caller, first),
    ):
        comparison = one(
            rf"Execute: Processing PC \({pc(label)}=>\S+, "
            rf"\[tid:0\] \[sn:{sn}\]\.\n"
            rf"[^\n]*RegFile: Access to int register {phys}, has data {value}\n"
            rf"[^\n]*RegFile: Access to int register \d+, has data {value}\b"
        )
        if label == "first_read":
            times["first_read"] = comparison
            if captured:
                ordered(result, comparison)
    for label, value in (
        ("slot", expected_slot),
        ("before", pc("before_sentinel")),
        ("after", pc("after_sentinel")),
    ):
        address = slot if label == "slot" else pc(f"{label}_address")
        pattern = r"(?:0x)?0" if int(value, 0) == 0 else value
        check_readback(events, label, address, pattern)
    writers = re.findall(
        rf"D-Cache: Writing back store idx:\d+ PC:\S+ to Addr:{slot}, "
        r"data:\S+ \[sn:(\d+)\]",
        text,
    )
    require(
        writers == ([save] if captured else []),
        f"Unexpected trusted-slot writes: {writers}",
    )
    ordered(
        first_retire,
        retired("verify_slot"),
        retired("verify_before"),
        retired("verify_after"),
        retired("pass"),
    )
    ordered(leave, first_retire)
    stamps = []
    for name, event in sorted(times.items(), key=lambda item: item[1].start()):
        line_start = text.rfind("\n", 0, event.start()) + 1
        tick_end = text.index(":", line_start)
        stamps.append(f"{name}={int(text[line_start:tick_end])}")
    value_written = actual[1] if overwritten else "none"
    print(
        f"{case}: SAVE={save} SQ={sq_index} owner={owner} P{held} "
        f"branch={branch_sn} first_read={first} restored=P{restored} "
        f"value={caller} owner_data={value_written} ticks " + " ".join(stamps)
    )
