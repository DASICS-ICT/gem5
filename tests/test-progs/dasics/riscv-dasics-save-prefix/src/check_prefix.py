# SPDX-License-Identifier: BSD-3-Clause
"""Check DASICS SAVE, borrower and reload behavior in a single-hart O3 trace."""

import argparse
import configparser
import gzip
import re
import subprocess
import sys
from collections import deque
from pathlib import Path

from prefix_trace import (
    INTEGER_FIFO,
    REG_READ,
    RetirementTrace,
    check_squash_returns,
    ordered,
    require,
    rob_squash_window,
)
from save_capture import (
    check_save_data,
    save_permit_gate,
)


def check_trace(events):
    trace, symbols = events.text, events.symbols
    find = events.find

    # PC identifies the guest's static write window. All subsequent joins use
    # the dynamic identity so repeated fetches cannot supply missing events.
    candidates = []
    for match in re.finditer(
        r"^ *(\d+): .*?: PRF save-inject tid=0 sn=(\d+) owner=(\d+) "
        r"pc=(0x[\da-f]+) phys=(\d+) gen=(\d+) need=(\d+) free=(\d+)$",
        trace,
        re.MULTILINE,
    ):
        pc = int(match[4], 16)
        if symbols["prefix_writes"] <= pc < symbols["prefix_writes_end"]:
            candidates.append(match)
    require(
        len(candidates) == 1,
        f"Expected one SAVE in the write window, saw {len(candidates)}",
    )
    inject = candidates[0]
    tick, save, owner = map(int, inject.group(1, 2, 3))
    pc, phys, gen = inject.group(4, 5, 6)
    require(int(inject[7]) > int(inject[8]), "No integer register shortage")
    require(
        len(
            re.findall(rf"PRF save-inject tid=0 sn=\d+ owner={owner}\b", trace)
        )
        == 1,
        f"Duplicate SAVE for owner {owner}",
    )

    head = (
        r"^ *(\d+): .*?: \[tid:0\] Processing instruction "
        rf"\[sn:{owner}\] with PC \({pc}=>"
    )
    find(head, end=inject.start())
    borrow = find(
        rf"PRF borrow tid=0 sn={owner} pc={pc} arch=(\d+) old=(\d+) "
        rf"new={phys} gen={gen}\b",
        inject.end(),
    )
    retries = re.compile(head, re.MULTILINE).finditer(
        trace, inject.end(), borrow.start()
    )
    retry = next((entry for entry in retries if int(entry[1]) > tick), None)
    require(retry, "Owner was never retried in a later cycle")
    arch, old = borrow.groups()
    require(old != phys, "Borrow did not change the destination mapping")
    renamed = find(
        rf"PRF rename tid=0 sn={owner} pc={pc} arch={arch} old={old} "
        rf"new={phys}\b",
        borrow.end(),
    )

    protect = find(rf"PRF protect tid=0 sn={gen} arch=8 phys={phys}\b")
    hold = find(
        rf"PRF hold tid=0 sn=\d+ arch=8 phys={phys}\b",
        protect.end(),
        inject.start(),
    )
    pc_state = rf"\({pc}=>\S+"

    def rob_insert(sn):
        return rf"\[tid:0\] \[sn:{sn}\] Inserting PC {pc_state} into ROB\."

    save_rob = find(rob_insert(save), inject.end())
    owner_rob = find(rob_insert(owner), max(save_rob.end(), renamed.end()))
    iq = find(
        rf"Adding instruction \[sn:{owner}\] PC {pc_state} to the IQ\.",
        renamed.end(),
    )
    ready = find(
        rf"PRF borrow-wait tid=0 owner={owner} operands_ready=1\b",
        renamed.end(),
    )
    find(r"Thread 0: Issuing instruction PC ")
    issued = rf"Thread 0: Issuing instruction PC \S+ \[sn:{owner}\]"
    resident = re.search(
        rf"PRF save-resident tid=0 sn={save} owner={owner} arch=8 "
        rf"phys={phys} gen={gen} addr={symbols['prefix_save_address']:#x}\b",
        trace,
    )
    if resident is None:
        require(not re.search(issued, trace), f"Borrower {owner} issued")

    branch = find(
        r"\[tid:0\] Squashing due to branch mispred "
        rf"PC:{symbols['prefix_branch']:#x} \[sn:(\d+)\]",
        max(owner_rob.end(), iq.end(), ready.end()),
    )
    boundary = int(branch[1])
    find(
        rf"PRF save-sq tid=0 sn={save} va={symbols['prefix_save_address']:#x} "
        rf"data={symbols['prefix_caller_value']:#x}\b",
        inject.end(),
        branch.start(),
    )
    owner_squash = check_pair_squash(events, branch, pc, save, owner)
    from check_retain_squash import check_retained_write

    check_retained_write(
        events,
        "PRF",
        save,
        hex(symbols["prefix_save_address"]),
        hex(symbols["prefix_caller_value"]),
        branch,
    )

    undo = find(
        rf"PRF borrow-undo tid=0 sn={owner} arch={arch} phys={phys} "
        rf"restored={old} gen={gen}\b",
        branch.end(),
    )
    cancel = find(
        rf"PRF save-cancel tid=0 sn={save} owner={owner} phys={phys} "
        rf"gen={gen} boundary={boundary}\b",
        undo.end(),
    )
    if resident is not None:
        check_early_squash(
            events, inject, ready, resident, branch, hold, cancel
        )
        return
    release = find(
        rf"PRF release tid=0 sn=\d+ arch=8 phys={phys}\b",
        max(cancel.end(), owner_squash.end()),
    )
    # The most recent FIFO operation establishes P was allocated at the hold.
    fifo = re.compile(rf"(Enqueue|Dequeue) integer P{phys}\b")
    before_hold = list(fifo.finditer(trace, 0, hold.start()))
    require(
        before_hold and before_hold[-1][1] == "Dequeue",
        f"P{phys} was not allocated when the s0 overwrite retired",
    )
    require(
        not fifo.search(trace, hold.end(), release.start()),
        f"Held P{phys} crossed the integer free list",
    )
    find(
        rf"PRF retire tid=0 sn=\d+ pc={symbols['prefix_pass']:#x}\b",
        owner_squash.end(),
    )
    print(
        f"tid=0 branch={boundary} SAVE={save} owner={owner} pc={pc} "
        f"borrowed s0/P{phys} for x{arch}, retried at {retry[1]} after "
        f"injection at {tick}. Both squashed; captured spill persisted. "
        "Guest checks passed."
    )


def check_early_squash(events, inject, ready, resident, branch, hold, cancel):
    one, trace, symbols = events.one, events.text, events.symbols
    save, owner, pc, phys, gen = inject.group(2, 3, 4, 5, 6)
    slot, value = (
        symbols["prefix_save_address"],
        symbols["prefix_caller_value"],
    )
    captured = one(
        rf"PRF save-capture tid=0 sn={save} sq=\d+ data={value:#x}\b"
    )
    check_save_data(events, "PRF", save, phys, pc, slot, value)
    permit = one(
        rf"PRF borrow-release tid=0 save={save} owner={owner} operands_ready=1\b"
    )
    issue = one(rf"PRF borrow-issue tid=0 owner={owner} phys={phys}\b")
    borrowed_value = 0x300 + (int(pc, 16) - symbols["prefix_writes"]) // 4
    written = one(
        rf"Execute: Processing PC \({pc}=>\S+, \[tid:0\] \[sn:{owner}\]\.\n"
        rf"[^\n]*RegFile: Setting int register {phys} to {borrowed_value:#x}\b"
    )
    ordered(inject, captured, resident, permit, issue, written, branch)
    ordered(ready, permit)
    freed = one(rf"PRF save-free tid=0 sn={save} phys={phys} gen={gen}\b")
    ordered(cancel, freed)
    moves = list(
        re.finditer(
            rf"(Enqueue|Dequeue) integer P{phys}\b", trace[hold.end() :]
        )
    )
    require(
        moves
        and moves[0][1] == "Enqueue"
        and hold.end() + moves[0].start() > freed.end()
        and (len(moves) == 1 or moves[1][1] == "Dequeue"),
        f"Abandoned P{phys} was not returned once before its next allocation",
    )
    require(
        not re.search(
            rf"PRF release tid=0 sn=\d+ arch=8 phys={phys}\b", trace
        ),
        "LEAVE restored the overwritten caller physical register",
    )
    load = one(
        r"PRF load-inject tid=0 sn=(\d+) owner=(\d+) pc=(0x[\da-f]+) "
        rf"arch=8 new=(\d+) addr={slot:#x}\b"
    )
    load_sn, reader, read_pc, restored = load.groups()
    result = one(
        rf"PRF load-result tid=0 sn={load_sn} phys={restored} "
        rf"addr={slot:#x} value={value:#x}\b"
    )
    loaded = one(
        rf"PRF load-retire tid=0 sn={load_sn} owner={reader} arch=8 "
        rf"phys={restored} addr={slot:#x}\b"
    )
    read = one(
        rf"Execute: Processing PC \({read_pc}=>\S+, \[tid:0\] \[sn:{reader}\]\.\n"
        rf"{REG_READ} {restored}, has data {value:#x}\b"
    )
    passed = one(rf"PRF retire tid=0 sn=\d+ pc={symbols['prefix_pass']:#x}\b")
    ordered(branch, load, result, read, passed)
    ordered(result, loaded, passed)
    print(
        f"SAVE {save} captured {value:#x}; owner {owner} overwrote P{phys} "
        f"before branch {branch[1]}. Squash returned P once; LOAD {load_sn} "
        f"restored A through its fixed slot. Guest checks passed."
    )


def check_pair_squash(events, branch, pc, prefix, owner):
    require(int(branch[1]) < int(prefix), "Branch is younger than its pair")
    start, stop = rob_squash_window(events, branch)
    squash = rf"\[tid:0\] Squashing instruction PC \({pc}=>\S+, seq num "
    owner_squash = events.find(rf"{squash}{owner}\.", start, stop)
    events.find(rf"{squash}{prefix}\.", owner_squash.end(), stop)
    retired = rf"PRF retire tid=0 sn=(?:{prefix}|{owner})\b"
    require(not re.search(retired, events.text), "Wrong-path pair retired")
    return owner_squash


def check_retirement(events, case):
    trace, symbols = events.text, events.symbols
    one, pc, retired = events.one, events.pc, events.retired

    bounds = case in ("bounds", "bounds-s1", "gpr")
    saved_arch = symbols.get("prefix_arch", 9 if case == "bounds-s1" else 8)
    pressure_reg = symbols.get("prefix_pressure_reg", 7)
    if bounds:
        # Any one of B's adjacent integer writes can exhaust the FIFO.
        borrower_pc = one(
            r"PRF save-inject tid=0 sn=\d+ owner=\d+ pc=(0x[\da-f]+) "
        )[1]
        require(
            symbols["untrusted_start"]
            <= symbols["prefix_pressure_begin"]
            <= int(borrower_pc, 16)
            < symbols["prefix_pressure_end"]
            <= symbols["untrusted_end"],
            "SAVE owner is outside B's untrusted register-pressure window",
        )
    else:
        borrower_pc = pc("borrower")

    # Follow the caller's P into the borrower and the callee's P to the FIFO.
    inject = one(
        rf"PRF save-inject tid=0 sn=(\d+) owner=(\d+) pc={borrower_pc} "
        r"phys=(\d+) gen=(\d+) need=1 free=0\b"
    )
    save, owner, held, gen = inject.groups()
    protect = one(
        rf"PRF protect tid=0 sn={gen} arch={saved_arch} phys={held}\b"
    )
    callee = one(
        rf"PRF rename tid=0 sn=(\d+) pc={pc('callee_write')} arch={saved_arch} "
        rf"old={held} new=(\d+)\b"
    )
    b_sn, b_phys = callee.groups()
    hold = one(rf"PRF hold tid=0 sn={b_sn} arch={saved_arch} phys={held}\b")
    ordered(protect, hold, inject)
    ordered(callee, hold)
    require(b_phys != held, "The callee did not replace the caller's mapping")

    borrow = one(
        rf"PRF borrow tid=0 sn={owner} pc={borrower_pc} arch={pressure_reg} "
        rf"old=\d+ new={held} gen={gen}\b"
    )
    wait = one(rf"PRF borrow-wait tid=0 owner={owner} operands_ready=1\b")
    sq = one(
        rf"PRF save-sq tid=0 sn={save} va={pc('save_address')} "
        rf"data={pc('caller_value')}\b"
    )
    save_retire = one(rf"PRF save-retire tid=0 sn={save} owner={owner}\b")
    release = one(
        rf"PRF borrow-release tid=0 save={save} owner={owner} operands_ready=1\b"
    )
    require(trace.count("PRF borrow-release ") == 1, "Spurious SAVE permit")
    issue = one(rf"PRF borrow-issue tid=0 owner={owner} phys={held}\b")
    owner_retire = one(rf"PRF retire tid=0 sn={owner} pc={borrower_pc}\b")
    resident = one(
        rf"PRF save-resident tid=0 sn={save} owner={owner} arch={saved_arch} phys={held} "
        rf"gen={gen} addr={pc('save_address')}\b"
    )
    gate = save_permit_gate(
        events, "PRF", save, saved_arch, save_retire, resident
    )
    ordered(inject, borrow, wait, release, issue, owner_retire)
    ordered(gate, release)
    ordered(save_retire, owner_retire)
    ordered(
        inject,
        sq,
        one(rf"PRF retire tid=0 sn={save} pc={borrower_pc}\b"),
        save_retire,
    )

    leave_retire = retired("leave")
    leave = leave_retire[1]
    if case == "retire":
        first_attempt = events.find(
            rf"\[tid:0\] Processing instruction \[sn:{leave}\] "
            rf"with PC \({pc('leave')}=>\S+"
        )
        waits = list(
            re.finditer(
                rf"PRF leave-wait tid=0 sn={leave} save={save} owner={owner} gen={gen}\b",
                trace,
            )
        )
        if gate is not resident or first_attempt.start() < resident.start():
            require(waits, "LEAVE did not wait before its SAVE permit")
            ordered(borrow, first_attempt, waits[0], gate)
            ordered(waits[-1], gate)
        else:
            require(not waits, "LEAVE waited after s0 capture")
            ordered(resident, first_attempt)
    leave_slot = one(
        rf"PRF leave-slot tid=0 sn={leave} arch={saved_arch} old={b_phys} "
        rf"addr={pc('save_address')}\b"
    )
    slot_commit = one(
        rf"PRF slot-commit tid=0 sn={leave} arch={saved_arch} addr={pc('save_address')}\b"
    )
    freed = one(
        rf"PRF leave-slot-retire tid=0 sn={leave} arch={saved_arch} old={b_phys}\n"
        rf"[^\n]*Enqueue integer P{b_phys}\b"
    )
    ordered(resident, leave_slot, slot_commit)
    ordered(save_retire, slot_commit)
    ordered(owner_retire, slot_commit, leave_retire, freed)
    next_pc = int(borrower_pc, 16) + 4
    if bounds and next_pc < symbols["prefix_pressure_end"]:
        # The next pressure write supersedes the borrower's mapping.
        # Its retirement returns the borrowed register independently of LEAVE.
        replaced = one(rf"PRF retire tid=0 sn=(\d+) pc={next_pc:#x}\b")
        mapping = one(
            rf"PRF rename tid=0 sn={replaced[1]} pc={next_pc:#x} arch={pressure_reg} "
            rf"old={held} new=\d+\b"
        )
        ordered(borrow, mapping, replaced)
        ordered(owner_retire, replaced, leave_retire)
        check_overwrite_return(events, held, hold, replaced[1], replaced)
    else:
        fifo = re.compile(rf"(?:Enqueue|Dequeue) integer P{held}\b")
        require(
            not fifo.search(trace, hold.end(), freed.start()),
            f"Borrowed P{held} crossed the free list before LEAVE retirement",
        )

    if bounds:
        if case == "bounds-s1":
            check_s1_recovery(events, gen, leave_retire)
        elif case == "gpr":
            check_gpr_protection(events, gen, held, saved_arch)
            check_store_reload(events, saved_arch, leave_retire)
        check_save_bounds(
            events, borrower_pc, inject, sq, issue, owner_retire, leave_retire
        )
        return
    if case in (
        "load",
        "sequential-calls",
        "load-squash",
        "first-rmw",
        "first-rmw-squash",
        "leave-squash",
    ):
        require(
            pc("caller_value") == "0x401"
            and pc("borrower_value") != pc("caller_value"),
            "Caller value must be 0x401 and differ from the borrower's result",
        )
        # The floating load consumes the borrower's result as its address.
        cold = retired("cold_load")
        cold_access = one(
            rf"PRF send tid=0 sn={cold[1]} pc={pc('cold_load')} "
            rf"addr={pc('borrower_value')} size=8\b"
        )
        ordered(cold_access, cold, retired("check_callee"), leave_retire)
    if case == "sequential-calls":
        check_sequential_calls(events, save, leave_retire)
        return
    if case == "leave-squash":
        check_leave_squash(
            events, save, resident, callee, leave_slot, leave_retire, freed
        )
        return
    if case == "first-rmw":
        check_first_rmw(events, save, leave_slot, leave_retire)
        return
    if case in ("load-squash", "first-rmw-squash"):
        check_load_squash(
            events,
            leave_slot,
            leave_retire,
            save,
            rmw=case == "first-rmw-squash",
        )
        return
    if case == "load":
        check_first_read(
            events, inject, b_phys, leave_slot, leave_retire, freed
        )
        return

    first_write = retired("first_write")
    write = first_write[1]
    # The single SAVE must be the only Rename-generated op admitted to the
    # ROB. A pure overwrite must never inject a prefix load, even transiently.
    require(
        events.rob_prefixes == [save],
        "Unexpected internal operation in the pure-write workload",
    )
    mapping = one(rf"PRF slot-write tid=0 sn={write} arch=8 new=(\d+)\b")
    new = mapping[1]
    require(new != held, "Caller received the live borrower's register")
    overwrite = one(rf"PRF slot-overwrite tid=0 sn={write} arch=8 new={new}\b")
    consumer = retired("consumer")
    source = one(
        rf"Processing instruction \[sn:{consumer[1]}\] with PC "
        rf"\({pc('consumer')}=>[^\n]+\n[^\n]*"
        rf"Looking up integer arch reg 8, got phys reg {new} \(integer\)"
    )
    ordered(leave_slot, mapping, source, consumer)
    ordered(slot_commit, overwrite, first_write, consumer)
    ordered(consumer, retired("check_slot"), retired("pass"))
    print(
        f"tid=0 SAVE={save} stored {pc('caller_value')} at {pc('save_address')}. "
        f"Borrower {owner} issued on P{held} and retired. LEAVE {leave} "
        f"returned callee P{b_phys}. Caller wrote P{new} and verified both "
        "the computed results and the saved value."
    )


def check_sequential_calls(events, save, first_leave):
    pc, one, retired = events.pc, events.one, events.retired
    slot = pc("save_address")
    second_leave = retired("second_leave")
    first_call = events.symbols["gate_call"]
    ordered(
        one(rf"PRF retire tid=0 sn=\d+ pc={first_call:#x}\b"),
        retired("callee_write"),
        first_leave,
        retired("second_protect"),
        retired("second_call"),
        retired("second_entry"),
        retired("second_write"),
        retired("check_entry"),
        retired("check_second"),
        second_leave,
    )
    # The second domain sees zero and can replace its own view of s0.
    executed_operands(events, "check_entry", r"(?:0x)?0")
    value = pc("second_value")
    executed_operands(events, "check_second", value, value)

    inject = one(
        rf"PRF load-inject tid=0 sn=(\d+) owner=(\d+) pc={pc('first_read')} "
        rf"arch=8 new=(\d+) addr={slot} "
    )
    load, owner, phys = inject.groups()
    require(
        events.rob_prefixes == [save, load]
        and events.text.count("PRF save-inject ") == 1
        and events.text.count("PRF save-sq ") == 1
        and events.text.count("PRF load-inject ") == 1,
        "Expected one SAVE in the first call and one LOAD after both calls",
    )
    restored = one(
        rf"PRF leave-slot tid=0 sn={second_leave[1]} arch=8 "
        rf"old=\d+ addr={slot}\b"
    )
    ordered(restored, inject)
    _, read = check_reloaded_store(events, inject, load, owner, phys)
    check_load_signature(events, second_leave, read, retired("verify_reuse"))
    print(
        f"tid=0 SAVE={save} LOAD={load} slot={slot} value={pc('caller_value')}. "
        f"Second callee read zero, wrote {value}, and left s0 for A to reload."
    )


def check_first_read(
    events, save_inject, callee_phys, leave_slot, leave, freed
):
    trace = events.text
    pc, one, retired = events.pc, events.one, events.retired
    save, borrower, held = save_inject.group(1, 2, 3)
    first_pc = pc("first_read")
    slot = pc("save_address")
    inject = one(
        rf"PRF load-inject tid=0 sn=(\d+) owner=(\d+) pc={first_pc} "
        rf"arch=8 new={callee_phys} addr={slot} free=(\d+)\b"
    )
    load, consumer, free_after = inject.groups()
    require(trace.count("PRF load-inject ") == 1, "Unexpected extra LOAD")
    require(
        events.rob_prefixes == [save, load],
        "Expected exactly the original SAVE and the first reader's LOAD in ROB",
    )
    stall = re.search(
        rf"PRF load-wait tid=0 sn={consumer} pc={first_pc} arch=8 "
        rf"addr={slot} dests=0 need=1 free=0\b",
        trace,
    )
    require(
        stall, "The memory-resident store source never waited for a register"
    )
    ordered(leave_slot, stall, leave, freed)

    # SAVE observed an empty FIFO. Replay actual pushes and pops to establish
    # its state at the first stall, independently of the load-wait count.
    available = deque()
    for op, phys in INTEGER_FIFO.findall(
        trace, save_inject.end(), stall.start()
    ):
        if op == "Enqueue":
            available.append(phys)
        else:
            require(
                available and available.popleft() == phys,
                f"Unexpected integer FIFO dequeue of P{phys}",
            )
    require(
        not available, f"Integer FIFO still had {list(available)} at stall"
    )

    # LEAVE must supply the first available register. Younger retirements
    # in the same batch may enqueue behind it before Rename retries.
    moves = list(INTEGER_FIFO.finditer(trace, stall.end(), inject.start()))
    pops = [event for event in moves if event[1] == "Dequeue"]
    require(
        moves
        and moves[0].groups() == ("Enqueue", callee_phys)
        and moves[0].end() == freed.end(),
        "An ordinary register became available before LEAVE returned the callee's",
    )
    require(
        len(pops) == 1
        and pops[0][2] == callee_phys
        and len(moves) - 2 == int(free_after),
        "The prefix did not take the register returned by LEAVE from the FIFO",
    )
    mapping = one(
        rf"PRF rename tid=0 sn={load} pc={first_pc} arch=8 "
        rf"old=-1 new={callee_phys} free={free_after}\b"
    )
    earlier_mapping = re.compile(r"PRF rename tid=0 sn=\d+ pc=\S+ arch=8\b")
    require(
        not earlier_mapping.search(trace, leave_slot.end(), mapping.start()),
        "s0 received a physical mapping before LOAD",
    )
    ordered(freed, pops[0], mapping, inject)

    source, consumer_retired = check_reloaded_store(
        events, inject, load, consumer, callee_phys
    )

    # The next read is also a write. Its input must still see the loaded
    # register, while its integer destination gets a distinct new register.
    reuse = retired("reuse")
    reread = one(
        rf"\[tid:0\] Processing instruction \[sn:{reuse[1]}\] with PC "
        rf"\({pc('reuse')}=>[^\n]+\n[^\n]*\[tid:0\] "
        rf"Looking up integer arch reg 8, got phys reg {callee_phys} \(integer\)"
    )
    new_dest = one(
        rf"PRF rename tid=0 sn={reuse[1]} pc={pc('reuse')} arch=8 "
        rf"old={callee_phys} new=(\d+)\b"
    )
    require(
        new_dest[1] not in (held, callee_phys), "RMW reused a live register"
    )
    ordered(source, reread, new_dest, reuse)
    check_load_signature(
        events, consumer_retired, reuse, retired("verify_reuse")
    )
    print(
        f"tid=0 SAVE={save} retained {pc('caller_value')} at {slot}. "
        f"Borrower {borrower} retired on P{held}. First read {consumer} "
        f"waited with zero integer destinations and an empty FIFO. LEAVE {leave[1]} "
        f"returned P{callee_phys} to LOAD {load}. The store and later RMW "
        f"read P{callee_phys}, and the guest verified both values and the borrower."
    )


def load_writeback(events, load, load_pc, phys, check_prf):
    slot = events.pc("save_address")
    value = events.pc("caller_value")
    access = rf"tid=0 sn={load} pc={load_pc} addr={slot} size=8\b"
    send = events.one(rf"PRF send {access}")
    response = events.one(rf"PRF response {access}")
    result = events.one(
        rf"PRF load-result tid=0 sn={load} phys={phys} "
        rf"addr={slot} value={value}\b"
    )
    ordered(send, response, result)
    if check_prf:
        events.find(
            rf"RegFile: Setting int register {phys} to {value}\b",
            response.end(),
            result.start(),
        )
    return send, result


def check_reloaded_store(
    events, inject, load, consumer, phys, *, check_prf=False
):
    trace = events.text
    pc, one, retired = events.pc, events.one, events.retired
    first_pc = pc("first_read")
    slot = pc("save_address")

    def first_issue(sn):
        # Translation can reissue the same DynInst. Its earliest issue must
        # already satisfy its input dependencies.
        event = re.search(
            rf"Thread 0: Issuing instruction PC \({first_pc}=>\S+ \[sn:{sn}\]",
            trace,
        )
        require(event, f"Missing IQ issue for SN {sn}")
        return event

    source = one(
        rf"PRF load-consumer tid=0 sn={consumer} src=\d+ "
        rf"phys={phys} ready=([01])\b"
    )
    send, result = load_writeback(events, load, first_pc, phys, check_prf)
    load_retired = one(
        rf"PRF load-retire tid=0 sn={load} owner={consumer} arch=8 "
        rf"phys={phys} addr={slot}\b"
    )
    consumer_retired = retired("first_read", consumer)
    ordered(
        inject,
        first_issue(load),
        send,
        result,
        retired("first_read", load),
        load_retired,
        consumer_retired,
    )
    store_issue = first_issue(consumer)
    ordered(inject, source, store_issue)
    if source.start() < result.start():
        require(
            source[1] == "0",
            "The store source was ready before LOAD writeback",
        )
    stored = one(
        rf"Doing write to store idx \d+, addr {pc('result_address')} "
        rf"\| storeHead:\d+ \[sn:{consumer}\]"
    )
    ordered(result, store_issue, stored, consumer_retired)
    return source, consumer_retired


def check_load_signature(events, *retirements):
    pc, retired = events.pc, events.retired
    ordered(
        *retirements,
        retired("check_borrower"),
        retired("check_result"),
        retired("verify_result"),
        retired("check_slot"),
        retired("verify_slot"),
        retired("pass"),
    )
    require(
        not re.search(
            rf"PRF retire tid=0 sn=\d+ pc={pc('bad')}\b", events.text
        ),
        "Guest retired its failure signature",
    )


def load_allocation(events, name):
    pc = events.pc(name)
    inject = events.one(
        rf"PRF load-inject tid=0 sn=(\d+) owner=(\d+) pc={pc} "
        rf"arch=8 new=(\d+) addr={events.pc('save_address')} free=(\d+)\b"
    )
    load, owner, phys, free = inject.groups()
    mapping = events.one(
        rf"PRF rename tid=0 sn={load} pc={pc} arch=8 old=-1 "
        rf"new={phys} free={free}\b"
    )
    # This iteration of the Rename loop processes just the prefix. Tie the
    # FIFO pop to this rename, even if another allocation reused the same P.
    start = events.text.rfind(
        "[tid:0] Sending instructions to IEW.", 0, mapping.start()
    )
    require(start >= 0, f"Missing Rename iteration for LOAD {load}")
    moves = list(INTEGER_FIFO.finditer(events.text, start, mapping.start()))
    require(
        len(moves) == 1 and moves[0].groups() == ("Dequeue", phys),
        f"LOAD {load} did not dequeue P{phys} from the ordinary integer FIFO",
    )
    ordered(moves[0], mapping, inject)
    return inject, moves[0]


def check_first_rmw_elf(nm, elf, symbols, squash):
    if squash:
        first = symbols["prefix_wrong_read"]
        store = symbols["prefix_wrong_store"]
        top = symbols["a_stack_top"]
        require(
            symbols["a_stack_bottom"] <= top - 16
            and symbols["prefix_wrong_address"] == top - 16
            and symbols["prefix_result_address"] == top - 8,
            "Expected two caller-owned stack words below a_stack_top",
        )
        stores = [
            (store, "fe813823", "sd s0,-16(sp)"),
            (symbols["prefix_first_read"], "fe813c23", "sd s0,-8(sp)"),
        ]
    else:
        first = symbols["prefix_first_read"]
        store = symbols["prefix_store_result"]
        stores = [(store, "fe813c23", "sd s0,-8(sp)")]
    require(
        store == first + 4, "Expected the result store right after the RMW"
    )
    disasm = subprocess.check_output(
        [
            nm.removesuffix("nm") + "objdump",
            "-d",
            f"--start-address={first}",
            f"--stop-address={stores[-1][0] + 4}",
            elf,
        ],
        text=True,
    )
    # Check the linked words at the probe PCs, independently of aliases.
    words = [(first, "00140413", "addi s0,s0,1"), *stores]
    for pc, word, instruction in words:
        require(
            re.search(rf"^ *{pc:x}:\s+{word}\b", disasm, re.MULTILINE),
            f"Expected {instruction} at {pc:#x}",
        )


def check_first_s0_use(events, leave_slot, q_pop):
    require(
        not re.search(
            r"Looking up integer arch reg 8,|Renaming arch reg 8 \(integer\)",
            events.text[leave_slot.end() : q_pop.start()],
        ),
        "An instruction used s0 between LEAVE and the first RMW's LOAD",
    )


def check_rmw_execution(events, inject, first):
    load, owner, q = inject.group(1, 2, 3)
    caller, incremented = events.pc("caller_value"), "0x402"
    one = events.one
    source = one(
        rf"PRF load-consumer tid=0 sn={owner} src=0 phys={q} ready=([01])\b"
    )
    dest = one(
        rf"PRF rename tid=0 sn={owner} pc={first} arch=8 old={q} new=(\d+)\b"
    )
    r = dest[1]
    ordered(inject, source, dest)
    moves = list(
        INTEGER_FIFO.finditer(events.text, source.end(), dest.start())
    )
    require(
        r != q and len(moves) == 1 and moves[0].groups() == ("Dequeue", r),
        f"RMW did not allocate a distinct destination after binding P{q}",
    )
    send, result = load_writeback(events, load, first, q, check_prf=True)
    if source.start() < result.start():
        require(source[1] == "0", "RMW source was ready before LOAD writeback")
    issue = events.find(
        rf"Thread 0: Issuing instruction PC \({first}=>\S+ \[sn:{owner}\]"
    )
    execute = one(
        rf"Execute: Processing PC \({first}=>\S+, \[tid:0\] \[sn:{owner}\]\.\n"
        rf"{REG_READ} {q}, has data {caller}\n"
        rf"[^\n]*RegFile: Setting int register {r} to {incremented}\b"
    )
    ordered(inject, send, result, issue, execute)
    ordered(dest, issue)
    return moves[0], execute


def check_first_rmw(events, save, leave_slot, leave):
    trace, one, pc = events.text, events.one, events.pc
    first = pc("first_read")
    slot, stack = pc("save_address"), pc("result_address")
    caller, incremented = pc("caller_value"), pc("result_value")
    require(slot != stack and incremented == "0x402", "Bad guest signatures")

    inject, q_pop = load_allocation(events, "first_read")
    load, owner, q = inject.group(1, 2, 3)
    ordered(leave_slot, q_pop, inject)
    check_first_s0_use(events, leave_slot, q_pop)
    require(
        trace.count("PRF load-inject ") == 1
        and events.rob_prefixes == [save, load],
        "Expected one SAVE and only the first RMW's LOAD",
    )

    r_pop, execute = check_rmw_execution(events, inject, first)
    r = r_pop[2]
    owner_retire = events.retired("first_read", owner)
    load_retire = one(
        rf"PRF load-retire tid=0 sn={load} owner={owner} arch=8 "
        rf"phys={q} addr={slot}\b"
    )
    ordered(execute, owner_retire)
    ordered(
        leave, events.retired("first_read", load), load_retire, owner_retire
    )

    store = events.retired("store_result")
    stored = store_data(
        events, pc("store_result"), store[1], r, incremented, stack
    )
    ordered(execute, stored, store)
    check_load_signature(events, owner_retire, store)
    check_readback(events, "result", stack, incremented)
    check_readback(events, "slot", slot, caller)

    check_overwrite_return(events, q, q_pop, owner, owner_retire)
    print(
        f"tid=0 LOAD {load} restored {caller} to P{q}. First RMW {owner} "
        f"read P{q}, wrote {incremented} to P{r}, and returned P{q} once. "
        f"Store {store[1]} read P{r}. The guest verified {incremented} at "
        f"{stack} and the original {caller} at {slot}."
    )


def store_data(events, store_pc, sn, phys, value, address):
    # Address translation may replay a store. Follow the execution that
    # actually populated this store's SQ entry, including its data operand.
    return events.one(
        rf"Executing store PC \({store_pc}=>\S+ \[sn:{sn}\]\n"
        rf"{REG_READ} \d+, has data \S+\n"
        rf"{REG_READ} {phys}, has data {value}\n"
        rf"[^\n]*Doing write to store idx \d+, addr {address} "
        rf"\| storeHead:\d+ \[sn:{sn}\]"
    )


def executed_operands(events, name, *values):
    retired = events.retired(name)
    operands = "\n".join(
        rf"{REG_READ} \d+, has data {value}\b" for value in values
    )
    return events.one(
        rf"Execute: Processing PC \({events.pc(name)}=>\S+, "
        rf"\[tid:0\] \[sn:{retired[1]}\]\.\n"
        rf"{operands}"
    )


def check_readback(events, name, address, value):
    # A forwarded load is valid too. Anchor the access and its comparison
    # to the dynamic instructions that actually retired.
    pc = events.pc
    check, verify = f"check_{name}", f"verify_{name}"
    read = events.retired(check)
    compared = events.retired(verify)
    access = events.find(
        rf"Executing load PC \({pc(check)}=>\S+, \[sn:{read[1]}\]\n"
        rf"{REG_READ} \d+, has data \S+\n"
        rf"[^\n]*Read called, [^\n]* addr: {address}\b"
    )
    # The wrong-store sentinel uses bnez; x0 needs no physical register.
    values = (value,) if name == "wrong" else (value, value)
    comparison = executed_operands(events, verify, *values)
    ordered(access, comparison, compared)


def check_bounds_setup(events):
    symbols = events.symbols
    slot = events.pc("save_address")
    require(
        symbols["prefix_slot_sentinel"] != symbols["prefix_caller_value"],
        "Expected a distinct sentinel in A's selected save slot",
    )
    output = symbols["output_buffer"]
    addr = symbols["prefix_save_address"]
    require(addr + 8 <= output or output + 8 <= addr, "B can write A's slot")
    # Only LibBound 0 is active. Both ELFs must install the same 8-byte RW
    # window and successfully store B's value in it before the tested access.
    for name, value in (
        ("bound_lo", output),
        ("bound_hi", output + 8),
        ("bound_cfg", 0xB),
    ):
        executed_operands(events, name, hex(value))
    init = events.retired("init_slot")
    initialized = store_data(
        events,
        events.pc("init_slot"),
        init[1],
        r"\d+",
        events.pc("slot_sentinel"),
        slot,
    )
    ordered(initialized, init)
    allowed = events.retired("allowed_store")
    written = store_data(
        events,
        events.pc("allowed_store"),
        allowed[1],
        r"\d+",
        events.pc("callee_value"),
        hex(output),
    )
    ordered(
        events.retired("bound_lo"),
        events.retired("bound_hi"),
        events.retired("bound_cfg"),
        init,
        allowed,
    )
    ordered(written, allowed)


def check_save_bounds(
    events, borrower_pc, inject, sq, issue, owner_retire, leave
):
    pc, one, retired = events.pc, events.one, events.retired
    save, owner, held = inject.group(1, 2, 3)
    caller, slot = pc("caller_value"), pc("save_address")
    check_save_data(
        events, "PRF", save, held, borrower_pc, int(slot, 0), int(caller, 0)
    )
    index = (
        int(borrower_pc, 16) - events.symbols["prefix_pressure_begin"]
    ) // 4
    owner_value = events.symbols["prefix_pressure_value"] + index
    owner_write = one(
        rf"Execute: Processing PC \({borrower_pc}=>\S+, "
        rf"\[tid:0\] \[sn:{owner}\]\.\n"
        rf"[^\n]*RegFile: Setting int register {held} to {owner_value:#x}\b"
    )
    resident = one(
        rf"PRF save-resident tid=0 sn={save} owner={owner} arch=(\d+) "
        rf"phys={held} gen=\d+ addr={slot}\b"
    )
    retirement = one(rf"PRF save-retire tid=0 sn={save} owner={owner}\b")
    gate = save_permit_gate(
        events, "PRF", save, int(resident[1]), retirement, resident
    )
    ordered(inject, gate, issue, owner_write, owner_retire, leave)
    ordered(sq, retirement, owner_retire)
    require(
        "Fault (DASICS check," not in events.text
        and events.symbols["trusted_start"]
        <= events.symbols["prefix_check_slot"]
        < events.symbols["trusted_end"],
        "Expected trusted A to inspect the slot after B returned",
    )
    executed_operands(
        events, "check_callee", pc("callee_value"), pc("callee_value")
    )
    check_readback(events, "result", pc("result_address"), caller)
    check_readback(events, "slot", slot, caller)
    ordered(
        owner_retire,
        retired("check_callee"),
        leave,
        retired("verify_result"),
        retired("verify_slot"),
        retired("pass"),
    )
    print(
        f"B's SAVE {save} at {borrower_pc} stored {caller} from P{held} "
        f"at {slot}. Owner {owner} issued and retired. A verified the slot."
    )


def check_s1_recovery(events, generation, leave):
    pc, one, retired = events.pc, events.one, events.retired
    protected = one(rf"PRF protect tid=0 sn={generation} arch=8 phys=(\d+)\b")
    resident = protected[1]
    one(rf"PRF release tid=0 sn={leave[1]} arch=8 phys={resident}\b")
    read = retired("read_resident")
    one(
        rf"Execute: Processing PC \({pc('read_resident')}=>\S+, "
        rf"\[tid:0\] \[sn:{read[1]}\]\.\n"
        rf"{REG_READ} {resident}, has data 0x401\n"
        rf"{REG_READ} \d+, has data 0x401\b"
    )
    check_readback(
        events,
        "resident_slot",
        hex(events.symbols["prefix_save_address"] - 8),
        pc("resident_sentinel"),
    )

    load_retire, store_retire = check_store_reload(events, 9, leave)
    ordered(
        leave, read, load_retire, store_retire, retired("verify_resident_slot")
    )
    print(
        f"A read s0=0x401 on its original P{resident}. Its slot retained its sentinel."
    )


def check_store_reload(events, arch, leave):
    # The internal LOAD and consuming guest store share a PC.
    pc, one, retired = events.pc, events.one, events.retired
    require(
        events.text.count("PRF load-inject ") == 1,
        f"Expected only the x{arch} LOAD",
    )
    first, slot = pc("first_read"), pc("save_address")
    load_inject = one(
        rf"PRF load-inject tid=0 sn=(\d+) owner=(\d+) pc={first} "
        rf"arch={arch} new=(\d+) addr={slot}\b"
    )
    load, owner, phys = load_inject.groups()
    consumer = one(
        rf"PRF load-consumer tid=0 sn={owner} src=1 phys={phys} ready=[01]\b"
    )
    value = pc("caller_value")
    load_result = one(
        rf"PRF load-result tid=0 sn={load} phys={phys} addr={slot} value={value}\b"
    )
    load_retire = one(
        rf"PRF load-retire tid=0 sn={load} owner={owner} arch={arch} phys={phys} addr={slot}\b"
    )
    stored = store_data(
        events, first, owner, phys, value, pc("result_address")
    )
    owner_retire = retired("first_read", owner)
    ordered(load_inject, consumer, stored, owner_retire)
    ordered(load_inject, load_result, stored, owner_retire)
    ordered(leave, load_retire, owner_retire)
    print(
        f"LOAD {load} restored x{arch}={value} from {slot} to P{phys} for store {owner}."
    )
    return load_retire, owner_retire


def check_gpr_protection(events, generation, phys, arch):
    pc, retired = events.pc, events.retired
    single = rf"PRF protect tid=0 sn={generation} arch=(\d+) phys=(\d+)\b"
    require(
        re.findall(single, events.text) == [(str(arch), phys)],
        "The committed CSR mask did not protect exactly the selected register",
    )
    mask = executed_operands(events, "mask_write", hex(1 << arch))
    init = retired("caller_init")
    events.one(
        rf"PRF rename tid=0 sn={init[1]} pc={pc('caller_init')} "
        rf"arch={arch} old=\d+ new={phys}\b"
    )
    protect = retired("protect", generation)
    read = retired("entry_read")
    events.one(
        rf"Execute: Processing PC \({pc('entry_read')}=>\S+, "
        rf"\[tid:0\] \[sn:{read[1]}\]\.\n"
        r"[^\n]*RegFile: Setting int register \d+ to (?:0x)?0\b"
    )
    ordered(mask, protect, read, retired("callee_write"))
    ordered(init, protect)


def check_store_bounds(events):
    trace, symbols = events.text, events.symbols
    one, pc, retired = events.one, events.pc, events.retired
    probe = symbols["fault_probe"]
    require(
        symbols["untrusted_start"] <= probe < symbols["untrusted_end"],
        "The denied store must execute in B",
    )
    fault = one(rf"Fault \(DASICS check, 24\) at PC: \({probe:#x}=>\S+")
    commit = events.find(
        r"\[tid:0\] \[sn:(\d+)\] Committing instruction with fault",
        fault.end(),
    )
    sn = commit[1]
    require(
        int(sn) % events.fetch_stride == 0,
        "The faulting store must be a guest instruction",
    )
    slot, sentinel = pc("save_address"), pc("slot_sentinel")
    require(
        pc("callee_value") != sentinel,
        "The denied write must change the sentinel if allowed",
    )
    executed = events.find(
        rf"Executing store PC \({probe:#x}=>\S+ \[sn:{sn}\]\n"
        rf"{REG_READ} \d+, has data {slot}\n"
        rf"{REG_READ} \d+, has data {pc('callee_value')}\b"
    )
    ordered(executed, fault, commit)
    require(
        not re.search(r"PRF (?:save-|borrow|load-inject)", trace)
        and not re.search(rf"PRF retire tid=0 sn=\d+ pc={probe:#x}\b", trace)
        and not re.search(
            rf"Doing write to store idx [^\n]*\[sn:{sn}\]", trace
        ),
        "The denied guest store reached the SQ data path or used a prefix",
    )
    executed_operands(events, "verify_tval", slot, slot)
    executed_operands(events, "verify_reason", "0x3", "0x3")
    check_readback(events, "slot", slot, sentinel)
    ordered(
        commit,
        retired("verify_tval"),
        retired("verify_reason"),
        retired("check_slot"),
        retired("verify_slot"),
        retired("pass"),
    )
    print(
        f"B's guest store {sn} at {probe:#x} raised DASICS cause 24, "
        f"reason 3, mtval={slot}. The handler read back {sentinel}."
    )


def check_leave_squash(
    events, save, resident, callee, right_slot, leave, freed
):
    trace, pc, one = events.text, events.pc, events.one
    b = callee[2]
    slot, recovered, result = map(
        pc, ("save_address", "recovered_address", "result_address")
    )
    require(
        len({slot, recovered, result}) == 3 and pc("callee_value") == "0x101",
        "Expected distinct frame and stack words and a callee value of 0x101",
    )

    wrong_pc = pc("wrong_leave")
    rob = one(
        rf"\[tid:0\] \[sn:(\d+)\] Inserting PC \({wrong_pc}=>\S+ into ROB\."
    )
    wrong_sn = rob[1]
    wrong_slot = one(
        rf"PRF leave-slot tid=0 sn={wrong_sn} arch=8 old={b} addr={slot}\b"
    )
    require(
        re.findall(r"PRF leave-slot tid=0 sn=(\d+) arch=8\b", trace)
        == [wrong_sn, leave[1]],
        "Expected exactly the wrong and correct LEAVE to consume the s0 slot",
    )
    branch_sn = events.retired("branch")[1]
    branch = one(
        rf"\[tid:0\] Squashing due to branch mispred PC:{pc('branch')} "
        rf"\[sn:({branch_sn})\]"
    )
    require(int(branch_sn) < int(wrong_sn), "LEAVE was older than the branch")
    ordered(resident, wrong_slot, rob, branch)
    start, stop = rob_squash_window(events, branch)
    events.find(
        rf"\[tid:0\] Squashing instruction PC \({wrong_pc}=>\S+, "
        rf"seq num {wrong_sn}\.",
        start,
        stop,
    )
    require(
        not re.search(
            rf"PRF (?:retire|slot-commit|leave-slot-retire|release) "
            rf"tid=0 sn={wrong_sn}\b",
            trace,
        ),
        "Wrong-path LEAVE committed a mapping or released a register",
    )
    request = events.find(
        rf"^ *(\d+): (\S+): \[tid:0\] \[squash sn:{branch_sn}\] "
        r"Squashing instructions\.",
        branch.end(),
        right_slot.start(),
    )
    undo = events.find(
        rf"^ *{request[1]}: {re.escape(request[2])}: \[tid:0\] Removing "
        rf"history entry with sequence number {wrong_sn} "
        rf"\(archReg: 8 \(integer\), newPhysReg: -1, prevPhysReg: {b}\)\.",
        request.end(),
        right_slot.start(),
    )

    read = events.retired("callee_read")
    read_pc = pc("callee_read")
    head = one(
        rf"\[tid:0\] Processing instruction \[sn:{read[1]}\] with PC "
        rf"\({read_pc}=>\S+"
    )
    sent = events.find(r"\[tid:0\] Sending instructions to IEW\.", head.end())
    # The first renamed s0 source after rollback belongs to the retired store.
    source = events.find(
        r"\[tid:0\] Looking up integer arch reg 8, got phys reg (\d+) "
        r"\(integer\)",
        undo.end(),
        sent.start(),
    )
    require(source[1] == b, "The recovered reader did not bind the callee P")
    ordered(undo, head, source, sent, right_slot)
    stored = store_data(events, read_pc, read[1], b, "0x101", recovered)
    ordered(
        source,
        stored,
        read,
        events.retired("check_recovered"),
        events.retired("verify_recovered"),
        right_slot,
    )
    check_readback(events, "recovered", recovered, "0x101")

    reload, pop = load_allocation(events, "first_read")
    load, owner, q = reload.group(1, 2, 3)
    ordered(right_slot, pop, reload)
    require(
        not re.search(
            r"Renaming arch reg 8 \(integer\)",
            trace[wrong_slot.end() : pop.start()],
        ),
        "s0 was rewritten between the wrong LEAVE and caller reload",
    )
    require(
        trace.count("PRF protect tid=0 ") == 1
        and not re.search(r"\[sn:\d+\] proreg\.\S+ rename access:", trace)
        and trace.count("PRF save-inject ") == 1
        and trace.count("PRF load-inject ") == 1,
        "Expected the original protection, one SAVE and one caller reload",
    )
    require(
        events.rob_prefixes == [save, load],
        "Unexpected internal operation in ROB",
    )

    # B remains allocated across the entire squash. Its next FIFO transition
    # must be the enqueue logged by retirement of the correct LEAVE.
    moves = re.compile(rf"(Enqueue|Dequeue) integer P{b}\b").finditer(
        trace, callee.end()
    )
    first, following = next(moves, None), next(moves, None)
    require(
        first
        and first.end() == freed.end()
        and (following is None or following[1] == "Dequeue"),
        f"P{b} did not return exactly once at correct LEAVE retirement",
    )

    _, consumer = check_reloaded_store(
        events, reload, load, owner, q, check_prf=True
    )
    caller = pc("caller_value")
    stored = store_data(events, pc("first_read"), owner, q, caller, result)
    ordered(reload, stored, consumer)
    ordered(leave, events.retired("first_read", load), consumer)
    check_load_signature(events, consumer)
    check_readback(events, "result", result, caller)
    check_readback(events, "slot", slot, caller)
    print(
        f"tid=0 SAVE {save} retired before branch {branch_sn} squashed "
        f"LEAVE {wrong_sn}. Store {read[1]} read 0x101 from restored P{b}. "
        f"LEAVE {leave[1]} recovered the same slot {slot} and returned P{b} "
        f"once. LOAD {load} restored {caller} to P{q} for store {owner}. "
        "The guest verified both stack words and the SAVE slot."
    )


def check_overwrite_return(events, q, held, owner, owner_retire):
    # The first feedback covering the owner can include younger retirements.
    headers = re.compile(
        r"(\d+): \S+: \[tid:0\] Removing a committed instruction from the "
        r"history buffer 0 \(size=\d+\), until \[sn:(\d+)\]\."
    )
    batches = headers.finditer(events.text, owner_retire.end())
    batch = next((m for m in batches if int(m[2]) >= int(owner)), None)
    require(batch, f"Missing Rename retirement feedback for writer {owner}")
    release = events.one(
        rf"\b{batch[1]}: \S+: \[tid:0\] Retiring rename of reg {q} "
        rf"\(integer\), \[sn:{owner}\]\.\n"
        rf" *{batch[1]}: \S+: Enqueue integer P{q}\b"
    )
    ordered(batch, release)
    fifo = re.compile(rf"(Enqueue|Dequeue) integer P{q}\b")
    moves = fifo.finditer(events.text, held.end())
    first_move = next(moves, None)
    require(
        first_move and first_move.end() == release.end(),
        f"Premature return of P{q}",
    )
    following = next(moves, None)
    require(
        following is None or following[1] == "Dequeue",
        f"Duplicate return of P{q}",
    )


def check_rmw_undo(events, branch, load, owner, q, r, undo):
    # Both history records belong to the same Rename::doSquash call. The
    # prefix immediately precedes its owner, so their undo records are adjacent.
    request = events.find(
        r"^ *(\d+): (\S+): \[tid:0\] \[squash sn:(\d+)\] Squashing instructions\.",
        branch.end(),
        undo.start(),
    )
    require(request[3] == branch[1], "Rename rolled back a different branch")
    header = rf" *{request[1]}: {re.escape(request[2])}: "

    def history_entry(sn, new, previous):
        return (
            rf"{header}\[tid:0\] Removing history entry with sequence number {sn} "
            rf"\(archReg: 8 \(integer\), newPhysReg: {new}, prevPhysReg: {previous}\)\.\n"
        )

    history = events.find(
        history_entry(owner, r, q) + history_entry(load, q, -1) + header,
        request.end(),
        undo.start(),
    )
    require(
        history.end() == undo.start(), "LOAD undo missing after RMW rollback"
    )


def check_load_squash(events, leave_slot, leave, save, *, rmw):
    trace = events.text
    pc, one, retired = events.pc, events.one, events.retired
    slot = pc("save_address")
    require(
        len({slot, pc("wrong_address"), pc("result_address")}) == 3,
        "The SAVE slot and the two store signatures must be distinct",
    )
    wrong, wrong_pop = load_allocation(events, "wrong_read")
    right, right_pop = load_allocation(events, "first_read")
    w_load, w_owner, q1 = wrong.group(1, 2, 3)
    r_load, r_store, q2 = right.group(1, 2, 3)
    require(int(w_owner) < int(r_load), "Correct path reused the wrong LOAD")
    require(trace.count("PRF load-inject ") == 2, "Expected two LOADs")
    require(
        events.rob_prefixes == [save, w_load, r_load],
        "Expected one SAVE and the two LOADs in ROB",
    )

    branch_sn = retired("branch")[1]
    branch = one(
        rf"\[tid:0\] Squashing due to branch mispred PC:{pc('branch')} "
        rf"\[sn:({branch_sn})\]"
    )
    wrong_pc = pc("wrong_read")

    def insertion(sn):
        return one(
            rf"\[tid:0\] \[sn:{sn}\] Inserting PC \({wrong_pc}=>\S+ into ROB\."
        )

    owner_rob = insertion(w_owner)
    ordered(leave, wrong_pop, wrong, insertion(w_load), owner_rob, branch)
    owner_squash = check_pair_squash(events, branch, wrong_pc, w_load, w_owner)
    undo = one(
        rf"PRF load-undo tid=0 sn={w_load} arch=8 phys={q1} addr={slot}\b"
    )
    ordered(branch, undo, right_pop, right)
    require(
        trace.count("PRF load-undo ") == 1,
        "Expected only the wrong LOAD to be undone",
    )

    pops = [wrong_pop]
    if rmw:
        check_first_s0_use(events, leave_slot, wrong_pop)
        r_pop, execute = check_rmw_execution(events, wrong, wrong_pc)
        r = r_pop[2]
        store_pc = pc("wrong_store")
        store_rob = events.find(
            rf"\[tid:0\] \[sn:(\d+)\] Inserting PC \({store_pc}=>\S+ into ROB\.",
            owner_rob.end(),
            branch.start(),
        )
        wrong_store = store_rob[1]
        stored = store_data(
            events, store_pc, wrong_store, r, "0x402", pc("wrong_address")
        )
        ordered(execute, stored, branch)
        events.find(
            rf"\[tid:0\] Squashing instruction PC \({store_pc}=>\S+, "
            rf"seq num {wrong_store}\.",
            branch.end(),
            owner_squash.start(),
        )
        require(
            not re.search(rf"PRF retire tid=0 sn={wrong_store}\b", trace),
            "Wrong-path store retired",
        )
        check_rmw_undo(events, branch, w_load, w_owner, q1, r, undo)
        pops.append(r_pop)
    else:
        source = one(
            rf"PRF load-consumer tid=0 sn={w_owner} src=\d+ phys={q1} ready=[01]\b"
        )
        ordered(wrong, source, owner_rob)
        send, result = load_writeback(
            events, w_load, wrong_pc, q1, check_prf=True
        )
        ordered(wrong, send, result, branch)
    check_squash_returns(events, undo, right_pop, pops)

    _, store_retire = check_reloaded_store(
        events, right, r_load, r_store, q2, check_prf=True
    )
    check_load_signature(
        events, store_retire, retired("check_wrong"), retired("verify_wrong")
    )
    if rmw:
        caller = pc("caller_value")
        stored = store_data(
            events, pc("first_read"), r_store, q2, caller, pc("result_address")
        )
        ordered(right, stored, store_retire)
        check_readback(events, "wrong", pc("wrong_address"), "0")
        check_readback(events, "result", pc("result_address"), caller)
        check_readback(events, "slot", slot, caller)
        print(
            f"tid=0 branch {branch_sn} squashed LOAD {w_load} and RMW {w_owner} "
            f"after it read {caller} from P{q1} and wrote 0x402 to P{r}. "
            f"Rename undid P{r} -> P{q1} -> slot {slot} and returned both once. "
            f"LOAD {r_load} restored {caller} to P{q2} for store {r_store}. "
            f"The guest verified the zero sentinel, stored value and SAVE slot."
        )
        return
    print(
        f"tid=0 LEAVE {leave[1]} retired. Branch {branch_sn} squashed LOAD "
        f"{w_load} after writeback and store {w_owner}. Undo restored slot {slot} and "
        f"returned P{q1} once. LOAD {r_load} reloaded 0x401 into P{q2}, "
        f"store {r_store} retired, and the guest verified both stack words."
    )


def check_frame(symbols, case, archived):
    base = symbols["context_frame"]
    size = symbols["context_frame_end"] - base
    require(
        size == 512 or (archived and size == 256),
        f"Unexpected trusted frame size: {size} bytes",
    )
    # Archived guests packed the saved registers at +40. The shared frame
    # places x8 and x9 at +56 and +64 according to their architectural index.
    s0 = base + (40 if size == 256 else 56)
    if case == "concurrent" or case.startswith("fpr"):
        require(
            size == 512, "Floating-point spills require the shared RV64 frame"
        )
    elif case == "gpr":
        arch = symbols["prefix_arch"]
        require(
            size == 512
            and 1 <= arch <= 31
            and symbols["prefix_mask_value"] == 1 << arch
            and symbols["prefix_save_address"] == base + 8 * (arch - 1),
            "The CSR mask or ABI slot does not match the selected integer register",
        )
    elif case.startswith("dual-"):
        require(
            symbols["prefix_s0_slot"] == s0
            and symbols["prefix_s1_slot"] == s0 + 8,
            "Dual SAVE slots do not match the frame ABI",
        )
    else:
        slot = s0 + 8 if case.startswith("bounds-s1") else s0
        require(
            symbols["prefix_save_address"] == slot,
            "SAVE slot does not match the frame ABI",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--case",
        choices=(
            "concurrent",
            "squash",
            "retire",
            "retain-squash",
            "retain-after-write",
            "retain-before-capture",
            "load",
            "sequential-calls",
            "load-squash",
            "first-rmw",
            "first-rmw-squash",
            "leave-squash",
            "bounds",
            "bounds-store",
            "bounds-s1",
            "bounds-s1-store",
            "gpr",
            "gpr-t0",
            "fpr",
            "fpr-save-squash",
            "fpr-fma-free0",
            "fpr-fma-free1",
            "fpr-fma-same",
            "fpr-fma-squash",
            "fpr-fma-replay",
            "fpr-mixed-fsd",
            "dual-load-free0",
            "dual-load-free1",
            "dual-load-same",
            "dual-load-squash",
            "dual-load-replay",
            "dual-load-fault",
        ),
        default="squash",
    )
    parser.add_argument("nm")
    parser.add_argument("gem5", nargs="?")
    parser.add_argument("config", nargs="?")
    parser.add_argument("elf")
    parser.add_argument("--outdir", type=Path)
    parser.add_argument("--trace", type=Path, help="check an existing trace")
    parser.add_argument(
        "--require-save-capture",
        action="store_true",
        help="require first-read and replay evidence when checking an archived trace",
    )
    parser.add_argument(
        "--limit-regression",
        choices=("mix", "branch", "fault", "fault-pair4"),
        help="require the directed witnesses for a concurrent matrix guest",
    )
    parser.add_argument(
        "--max-pending-borrows",
        nargs=2,
        type=int,
        metavar=("G", "F"),
        help="limit pending GPR and FPR borrows per thread (0 is unlimited)",
    )
    args = parser.parse_intermixed_args()
    if args.require_save_capture and args.case not in (
        "concurrent",
        "bounds",
        "bounds-s1",
        "gpr",
        "gpr-t0",
        "fpr",
        "fpr-save-squash",
        "retain-squash",
        "retain-after-write",
        "retain-before-capture",
    ):
        parser.error(
            "--require-save-capture is unavailable for this SAVE case"
        )
    require_capture = args.trace is None or args.require_save_capture
    if args.limit_regression and args.case != "concurrent":
        parser.error("--limit-regression requires --case concurrent")
    if args.max_pending_borrows is not None and any(
        n < 0 or n >= 2**32 for n in args.max_pending_borrows
    ):
        parser.error("--max-pending-borrows requires two unsigned integers")
    dual = args.case.startswith("dual-load-")
    fp = args.case.startswith("fpr")
    bounds = args.case.startswith("bounds") or args.case in ("gpr", "gpr-t0")
    denied_store = bounds and args.case.endswith("-store")
    s1_bounds = args.case.startswith("bounds-s1")
    trace = args.trace
    output = subprocess.check_output(
        [args.nm, "--defined-only", args.elf], text=True
    )
    symbols = {
        name: int(address, 16)
        for address, _, name in (row.split() for row in output.splitlines())
    }
    if args.case == "gpr-t0":
        require(symbols.get("prefix_arch") == 5, "Expected a t0 test ELF")
        args.case = "gpr"
    check_frame(symbols, args.case, archived=trace is not None)
    if trace is None:
        if not (args.gem5 and args.config and args.outdir):
            parser.error(
                "running the probe requires gem5, config and --outdir"
            )
        trace = args.outdir / "save-prefix.trace.gz"
        flags = "O3RegPressure,Rename,Commit,ROB,IQ,FreeList,LSQUnit"
        if (
            args.case == "concurrent"
            or bounds
            or dual
            or fp
            or args.case
            in (
                "sequential-calls",
                "load-squash",
                "first-rmw",
                "first-rmw-squash",
                "leave-squash",
                "retain-squash",
                "squash",
                "retire",
                "retain-after-write",
                "retain-before-capture",
            )
        ):
            flags += ",IEW"
        if bounds or dual or fp:
            flags += ",Faults"
        config_args = (
            ["--float-regs", "48"] if fp or args.case == "concurrent" else []
        )
        if args.max_pending_borrows is not None:
            config_args.extend(
                ["--max-pending-borrows", *map(str, args.max_pending_borrows)]
            )
        result = subprocess.run(
            [
                args.gem5,
                "--listener-mode=off",
                f"--outdir={args.outdir}",
                f"--debug-flags={flags}",
                f"--debug-file={trace.name}",
                args.config,
                *config_args,
                args.elf,
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        print(result.stdout, end="")
        if result.returncode:
            return (
                result.returncode
                if result.returncode > 0
                else 128 - result.returncode
            )
        require(
            "because semi:ADP_Stopped_ApplicationExit." in result.stdout,
            "Guest did not reach its semihosting exit",
        )

    if args.case == "concurrent":
        from check_concurrent import check_concurrent

        config = configparser.ConfigParser(interpolation=None)
        config.read(trace.parent / "config.ini")
        value = config.get(
            "system.cpu", "dasicsMaxPendingBorrows", fallback=None
        )
        # Older simulators and their traces predate this parameter.
        require(
            value is not None or args.max_pending_borrows is None,
            "Missing dasicsMaxPendingBorrows in config.ini",
        )
        limits = list(map(int, value.split())) if value is not None else [0, 0]
        if args.limit_regression or args.max_pending_borrows is not None:
            expected = args.max_pending_borrows or [0, 0]
            require(
                value is not None and limits == expected,
                f"Unexpected dasicsMaxPendingBorrows in config.ini: {limits}",
            )
        check_concurrent(
            trace,
            symbols,
            limits,
            regression=args.limit_regression,
            require_capture=require_capture,
        )
        return 0

    if dual:
        names = ["prefix_dual_read"]
        if args.case == "dual-load-squash":
            names.append("prefix_wrong_read")
        word = "008402b3" if args.case == "dual-load-same" else "009402b3"
        disasm = subprocess.check_output(
            [args.nm.removesuffix("nm") + "objdump", "-d", args.elf], text=True
        )
        for name in names:
            require(
                re.search(rf"^ *{symbols[name]:x}:\s+{word}\b", disasm, re.M),
                f"{name}: expected ADD to t0 with the selected integer sources",
            )
    if args.case in ("first-rmw", "first-rmw-squash"):
        check_first_rmw_elf(
            args.nm, args.elf, symbols, args.case == "first-rmw-squash"
        )
    if args.case == "gpr":
        arch = symbols["prefix_arch"]
        entry = (
            (arch << 20)
            | (arch << 15)
            | (6 << 12)
            | (symbols["prefix_entry_result_reg"] << 7)
            | 0x33
        )
        words = subprocess.check_output(
            [args.nm.removesuffix("nm") + "objdump", "-d", args.elf], text=True
        )
        for name, word in (("protect", 0x0000308B), ("entry_read", entry)):
            require(
                re.search(
                    rf"^ *{symbols['prefix_' + name]:x}:\s+{word:08x}\b",
                    words,
                    re.M,
                ),
                f"Unexpected instruction in {name}",
            )
        csr = re.search(
            rf"^ *{symbols['prefix_mask_write']:x}:\s+([0-9a-f]{{8}})\b",
            words,
            re.M,
        )
        # Ignore rs1, which varies when protecting the scratch register.
        require(
            csr and int(csr[1], 16) & ~(31 << 15) == 0x8B501073,
            "Expected csrw DASICS_PROREG_MASK,rs1",
        )
    if denied_store:
        probe = symbols["fault_probe"]
        disasm = subprocess.check_output(
            [
                args.nm.removesuffix("nm") + "objdump",
                "-d",
                f"--start-address={probe}",
                f"--stop-address={probe + 4}",
                args.elf,
            ],
            text=True,
        )
        encoding = "00973023" if s1_bounds else "00873023"
        require(
            re.search(rf"^ *{probe:x}:\s+{encoding}\b", disasm, re.MULTILINE),
            "The denied B instruction must store the selected register to 0(a4)",
        )
    opener = gzip.open if trace.suffix == ".gz" else open
    with opener(trace, "rt") as stream:
        # The first retired operation is the guest's reset instruction.
        first = next((line for line in stream if ": PRF retire " in line), "")
        boot = re.search(r"PRF retire tid=0 sn=(\d+) pc=0x80000000\b", first)
        require(boot, "Missing initial guest retirement")
        fetch_stride = int(boot[1])
        allowed = (2, 3, 4) if args.trace else (4,)
        require(
            fetch_stride in allowed, f"Unexpected Fetch stride {fetch_stride}"
        )
        if args.case != "squash":
            config = configparser.ConfigParser(interpolation=None)
            config.read(trace.parent / "config.ini")
            cpu = config["system.cpu"]
            require(
                cpu.getint("numROBEntries") == 128
                and cpu.getint("numPhysIntRegs") == 56
                and cpu.getboolean("dasicsSaveProbe"),
                "Expected the SAVE probe with ROB128 and 56 integer registers",
            )
            if args.case == "gpr":
                require(
                    cpu.getint("dasicsNumBorrowCandidates") == 31,
                    "Expected all 31 borrow candidates",
                )
            if fp:
                require(
                    fetch_stride == 4 and cpu.getint("numPhysFloatRegs") == 48,
                    "Expected three prefix slots and 48 floating registers",
                )
                entry = f"with PC ({symbols['trusted_entry']:#x}=>"
                first = next((line for line in stream if entry in line), "")
                require(
                    first, "Missing trusted entry for floating register probe"
                )
                events = RetirementTrace(
                    first + stream.read(),
                    symbols,
                    fetch_stride,
                    max_loads=3,
                    require_capture=require_capture,
                )
                if args.case == "fpr-fma-replay":
                    from check_fpr_replay import check_fpr_replay

                    check_fpr_replay(events)
                elif args.case == "fpr":
                    from check_fpr_single import check_fpr_single

                    check_fpr_single(events)
                elif args.case == "fpr-save-squash":
                    from check_fpr_save_squash import check_fpr_save_squash

                    check_fpr_save_squash(events)
                else:
                    from check_fpr_multi import check_fpr_multi

                    check_fpr_multi(events, args.case)
            elif dual:
                from check_dual import check_dual

                first = next(
                    (line for line in stream if "PRF protect " in line), ""
                )
                events = RetirementTrace(
                    first + stream.read(), symbols, fetch_stride, max_loads=2
                )
                check_dual(events, args.case)
            elif args.case.startswith("retain-"):
                from check_retain_squash import check_retain_squash

                entry = f"with PC ({symbols['trusted_entry']:#x}=>"
                first = next((line for line in stream if entry in line), "")
                require(first, "Missing trusted U-mode entry")
                events = RetirementTrace(
                    first + stream.read(),
                    symbols,
                    fetch_stride,
                    require_capture=True,
                )
                check_retain_squash(events, args.case)
            elif bounds:
                # Keep U-mode setup, including the initial sentinel store.
                entry = f"with PC ({symbols['trusted_entry']:#x}=>"
                first = next((line for line in stream if entry in line), "")
                require(first, "Missing trusted U-mode entry")
                events = RetirementTrace(
                    first + stream.read(),
                    symbols,
                    fetch_stride,
                    require_capture=require_capture,
                )
                check_bounds_setup(events)
                if denied_store:
                    check_store_bounds(events)
                else:
                    check_retirement(events, args.case)
            else:
                # Skip the machine-mode boot loop in the detailed trace.
                first = next(
                    (line for line in stream if "PRF protect " in line), ""
                )
                events = RetirementTrace(
                    first + stream.read(), symbols, fetch_stride
                )
                check_retirement(events, args.case)
        else:
            events = RetirementTrace(
                first + stream.read(), symbols, fetch_stride
            )
            check_trace(events)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ValueError as error:
        sys.exit(str(error))
