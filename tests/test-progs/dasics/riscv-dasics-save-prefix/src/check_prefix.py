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

REG_READ = r"[^\n]*RegFile: Access to int register"
INTEGER_FIFO = re.compile(r"(Enqueue|Dequeue) integer P(\d+)\b")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_trace(trace, symbols):
    events = RetirementTrace(trace, symbols)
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
    require(owner % 2 == 0 and save == owner - 1, "Wrong SAVE sequence")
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
        f"injection at {tick}. Both squashed. Guest checks passed."
    )


class RetirementTrace:
    def __init__(self, text, symbols):
        self.text = text
        self.symbols = symbols

    def one(self, pattern):
        matches = list(re.finditer(pattern, self.text))
        require(
            len(matches) == 1, f"Expected one {pattern}, saw {len(matches)}"
        )
        return matches[0]

    def find(self, pattern, start=0, end=None):
        stop = len(self.text) if end is None else end
        match = re.compile(pattern, re.MULTILINE).search(
            self.text, start, stop
        )
        require(match, f"Missing event matching {pattern}")
        return match

    def pc(self, name):
        return hex(self.symbols[f"prefix_{name}"])

    def retired(self, name, sn=r"(\d+)"):
        return self.one(rf"PRF retire tid=0 sn={sn} pc={self.pc(name)}\b")


def ordered(*events):
    for left, right in zip(events, events[1:]):
        require(
            left.end() <= right.start(),
            f"{left.group()} did not precede {right.group()}",
        )


def check_pair_squash(events, branch, pc, prefix, owner):
    boundary = int(branch[1])
    require(boundary < int(prefix), "Branch is younger than its prefix pair")
    # Commit calls ROB::squash synchronously. Multiple doSquash cycles can
    # belong to this request, up to the next ROB::squash.
    start = events.find(
        r"\n[^\n]*\[tid:0\] Redirecting to PC [^\n]+\n"
        r"[^\n]*Starting to squash within the ROB\.\n"
        rf"[^\n]*\[tid:0\] Squashing instructions until \[sn:{boundary}\]",
        branch.end(),
    )
    require(
        start.start() == branch.end(), "ROB request belongs to another branch"
    )
    next_request = events.text.find(
        "Starting to squash within the ROB.", start.end()
    )
    stop = next_request if next_request != -1 else len(events.text)
    squash = rf"\[tid:0\] Squashing instruction PC \({pc}=>\S+, seq num "
    owner_squash = events.find(rf"{squash}{owner}\.", start.end(), stop)
    events.find(rf"{squash}{prefix}\.", owner_squash.end(), stop)
    retired = rf"PRF retire tid=0 sn=(?:{prefix}|{owner})\b"
    require(not re.search(retired, events.text), "Wrong-path pair retired")
    return owner_squash


def check_retirement(trace, symbols, case):
    events = RetirementTrace(trace, symbols)
    one, pc, retired = events.one, events.pc, events.retired

    # Follow the caller's P into the borrower and the callee's P to the FIFO.
    inject = one(
        rf"PRF save-inject tid=0 sn=(\d+) owner=(\d+) pc={pc('borrower')} "
        r"phys=(\d+) gen=(\d+) need=1 free=0\b"
    )
    save, owner, held, gen = inject.groups()
    require(int(save) == int(owner) - 1 and int(owner) % 2 == 0, "Wrong pair")
    protect = one(rf"PRF protect tid=0 sn={gen} arch=8 phys={held}\b")
    callee = one(
        rf"PRF rename tid=0 sn=(\d+) pc={pc('callee_write')} arch=8 "
        rf"old={held} new=(\d+)\b"
    )
    b_sn, b_phys = callee.groups()
    hold = one(rf"PRF hold tid=0 sn={b_sn} arch=8 phys={held}\b")
    ordered(protect, hold, inject)
    ordered(callee, hold)
    require(b_phys != held, "The callee did not replace the caller's mapping")

    borrow = one(
        rf"PRF borrow tid=0 sn={owner} pc={pc('borrower')} arch=7 "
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
    owner_retire = retired("borrower", owner)
    ordered(inject, borrow, wait, save_retire, release, issue, owner_retire)
    ordered(inject, sq, retired("borrower", save), save_retire)

    leave_retire = retired("leave")
    leave = leave_retire[1]
    if case == "retire":
        waits = re.search(
            rf"PRF leave-wait tid=0 sn={leave} save={save} owner={owner} gen={gen}\b",
            trace,
        )
        require(waits, "LEAVE never waited for its pending SAVE")
        ordered(borrow, waits, save_retire)
    resident = one(
        rf"PRF save-resident tid=0 sn={save} owner={owner} arch=8 phys={held} "
        rf"gen={gen} addr={pc('save_address')}\b"
    )
    leave_slot = one(
        rf"PRF leave-slot tid=0 sn={leave} arch=8 old={b_phys} "
        rf"addr={pc('save_address')}\b"
    )
    slot_commit = one(
        rf"PRF slot-commit tid=0 sn={leave} arch=8 addr={pc('save_address')}\b"
    )
    freed = one(
        rf"PRF leave-slot-retire tid=0 sn={leave} arch=8 old={b_phys}\n"
        rf"[^\n]*Enqueue integer P{b_phys}\b"
    )
    ordered(save_retire, resident, leave_slot, slot_commit)
    ordered(owner_retire, slot_commit, leave_retire, freed)
    fifo = re.compile(rf"(?:Enqueue|Dequeue) integer P{held}\b")
    require(
        not fifo.search(trace, hold.end(), freed.start()),
        f"Borrowed P{held} crossed the free list before LEAVE retirement",
    )

    if case in ("load", "load-squash", "first-rmw", "first-rmw-squash"):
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
    inserted = re.findall(r"\[sn:(\d+)\] Inserting PC \S+ into ROB\.", trace)
    require(
        [sn for sn in inserted if int(sn) % 2] == [save],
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
    require(
        int(consumer) % 2 == 0 and int(load) == int(consumer) - 1,
        "LOAD did not occupy the first reader's prefix sequence number",
    )
    require(trace.count("PRF load-inject ") == 1, "Unexpected extra LOAD")
    inserted = re.findall(
        r"\[tid:0\] \[sn:(\d+)\] Inserting PC \S+ into ROB\.", trace
    )
    require(
        [sn for sn in inserted if int(sn) % 2] == [save, load],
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
    require(
        int(owner) % 2 == 0 and int(load) + 1 == int(owner),
        f"Wrong prefix sequence for {name}",
    )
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
    odd = [
        sn
        for sn in re.findall(
            r"\[sn:(\d+)\] Inserting PC \S+ into ROB\.", trace
        )
        if int(sn) % 2
    ]
    require(
        trace.count("PRF load-inject ") == 1 and odd == [save, load],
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

    check_rmw_return(events, q, q_pop, owner, owner_retire)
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
    operand = rf"{REG_READ} \d+, has data {value}\b"
    # The wrong-store sentinel uses bnez; its x0 operand needs no PRF read.
    operands = operand if name == "wrong" else rf"{operand}\n{operand}"
    comparison = events.one(
        rf"Execute: Processing PC \({pc(verify)}=>\S+, "
        rf"\[tid:0\] \[sn:{compared[1]}\]\.\n"
        rf"{operands}"
    )
    ordered(access, comparison, compared)


def check_rmw_return(events, q, q_pop, owner, owner_retire):
    # The first feedback covering the owner can include younger retirements.
    headers = re.compile(
        r"(\d+): \S+: \[tid:0\] Removing a committed instruction from the "
        r"history buffer 0 \(size=\d+\), until \[sn:(\d+)\]\."
    )
    batches = headers.finditer(events.text, owner_retire.end())
    batch = next((m for m in batches if int(m[2]) >= int(owner)), None)
    require(batch, f"Missing Rename retirement feedback for RMW {owner}")
    release = events.one(
        rf"\b{batch[1]}: \S+: \[tid:0\] Retiring rename of reg {q} "
        rf"\(integer\), \[sn:{owner}\]\.\n"
        rf" *{batch[1]}: \S+: Enqueue integer P{q}\b"
    )
    ordered(batch, release)
    fifo = re.compile(rf"(Enqueue|Dequeue) integer P{q}\b")
    moves = fifo.finditer(events.text, q_pop.end())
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


def check_squash_returns(events, undo, right_pop, pops):
    # freeingInProgress is drained contiguously on the first Rename cleanup.
    # A later squash or a later lifetime of the same P cannot supply a return.
    stop = right_pop.start()
    next_squash = events.text.find(
        "[tid:0] Squashing instructions due to squash from commit.",
        undo.end(),
        stop,
    )
    batch = events.find(
        r"^ *(\d+): \S+: \[tid:0\] Freeing phys regs of misspeculated instructions\."
        r"(?:\n *\1: \S+: Enqueue integer P\d+\b)*",
        undo.end(),
        stop if next_squash == -1 else next_squash,
    )
    for pop in pops:
        phys = pop[2]
        fifo = re.compile(rf"(Enqueue|Dequeue) integer P{phys}\b")
        moves = fifo.finditer(events.text, pop.end())
        release = next(moves, None)
        require(
            release
            and release[1] == "Enqueue"
            and batch.start() < release.start() < batch.end(),
            f"P{phys} did not return in its squash cleanup",
        )
        reuse = next(moves, None)
        require(
            reuse is None or reuse[1] == "Dequeue",
            f"P{phys} returned twice before reallocation",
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
    inserted = re.findall(
        r"\[tid:0\] \[sn:(\d+)\] Inserting PC \S+ into ROB\.", trace
    )
    require(
        [sn for sn in inserted if int(sn) % 2] == [save, w_load, r_load],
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--case",
        choices=(
            "squash",
            "retire",
            "load",
            "load-squash",
            "first-rmw",
            "first-rmw-squash",
        ),
        default="squash",
    )
    parser.add_argument("nm")
    parser.add_argument("gem5", nargs="?")
    parser.add_argument("config", nargs="?")
    parser.add_argument("elf")
    parser.add_argument("--outdir", type=Path)
    parser.add_argument("--trace", type=Path, help="check an existing trace")
    args = parser.parse_intermixed_args()
    trace = args.trace
    if trace is None:
        if not (args.gem5 and args.config and args.outdir):
            parser.error(
                "running the probe requires gem5, config and --outdir"
            )
        trace = args.outdir / "save-prefix.trace.gz"
        flags = "O3RegPressure,Rename,Commit,ROB,IQ,FreeList,LSQUnit"
        if args.case in ("load-squash", "first-rmw", "first-rmw-squash"):
            flags += ",IEW"
        result = subprocess.run(
            [
                args.gem5,
                "--listener-mode=off",
                f"--outdir={args.outdir}",
                f"--debug-flags={flags}",
                f"--debug-file={trace.name}",
                args.config,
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

    output = subprocess.check_output(
        [args.nm, "--defined-only", args.elf], text=True
    )
    symbols = {
        name: int(address, 16)
        for address, _, name in (row.split() for row in output.splitlines())
        if name.startswith("prefix_")
        or name in ("a_stack_bottom", "a_stack_top")
    }
    if args.case in ("first-rmw", "first-rmw-squash"):
        check_first_rmw_elf(
            args.nm, args.elf, symbols, args.case == "first-rmw-squash"
        )
    opener = gzip.open if trace.suffix == ".gz" else open
    with opener(trace, "rt") as stream:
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
            # Skip the machine-mode boot loop in the detailed trace.
            first = next(
                (line for line in stream if "PRF protect " in line), ""
            )
            check_retirement(first + stream.read(), symbols, args.case)
        else:
            check_trace(stream.read(), symbols)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ValueError as error:
        sys.exit(str(error))
