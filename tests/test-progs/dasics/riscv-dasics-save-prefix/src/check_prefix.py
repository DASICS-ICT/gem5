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


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_trace(trace, symbols):
    def find(pattern, start=0, end=None):
        stop = len(trace) if end is None else end
        match = re.compile(pattern, re.MULTILINE).search(trace, start, stop)
        require(match, f"Missing event matching {pattern}")
        return match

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
    require(boundary < save, "SAVE is older than the mispredicted branch")
    find(
        rf"PRF save-sq tid=0 sn={save} va={symbols['prefix_save_address']:#x} "
        rf"data={symbols['prefix_caller_value']:#x}\b",
        inject.end(),
        branch.start(),
    )
    start = find(r"Starting to squash within the ROB\.", branch.end())
    # doSquash can clear a single request in several cycles. Bound the
    # search before the next call to ROB::squash starts another request.
    next_request = trace.find(
        "Starting to squash within the ROB.", start.end()
    )
    stop = len(trace) if next_request == -1 else next_request
    cutoff = find(
        rf"\[tid:0\] Squashing instructions until \[sn:{boundary}\]",
        start.end(),
        stop,
    )
    squash = rf"\[tid:0\] Squashing instruction PC {pc_state}, seq num "
    owner_squash = find(rf"{squash}{owner}\.", cutoff.end(), stop)
    find(rf"{squash}{save}\.", owner_squash.end(), stop)
    normal_retire = rf"PRF retire tid=0 sn=(?:{save}|{owner})\b"
    require(not re.search(normal_retire, trace), "Wrong-path pair retired")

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
    require(
        pc("caller_value") == "0x401"
        and pc("borrower_value") != pc("caller_value"),
        "Caller value must be 0x401 and differ from the borrower's result",
    )
    # The floating load consumes the borrower's value as an address.
    # Its real request distinguishes an overwrite of P from a stale caller P.
    cold = retired("cold_load")
    cold_access = one(
        rf"PRF send tid=0 sn={cold[1]} pc={pc('cold_load')} "
        rf"addr={pc('borrower_value')} size=8\b"
    )
    ordered(cold_access, cold, retired("check_callee"), leave)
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
    fifo = re.compile(r"(Enqueue|Dequeue) integer P(\d+)\b")
    available = deque()
    for op, phys in fifo.findall(trace, save_inject.end(), stall.start()):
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
    moves = list(fifo.finditer(trace, stall.end(), inject.start()))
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
        rf"phys={callee_phys} ready=([01])\b"
    )
    send = one(rf"PRF send tid=0 sn={load} pc={first_pc} addr={slot} size=8\b")
    response = one(
        rf"PRF response tid=0 sn={load} pc={first_pc} addr={slot} size=8\b"
    )
    result = one(
        rf"PRF load-result tid=0 sn={load} phys={callee_phys} "
        rf"addr={slot} value={pc('caller_value')}\b"
    )
    load_retired = one(
        rf"PRF load-retire tid=0 sn={load} owner={consumer} arch=8 "
        rf"phys={callee_phys} addr={slot}\b"
    )
    consumer_retired = retired("first_read", consumer)
    ordered(
        inject,
        first_issue(load),
        send,
        response,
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
    ordered(
        consumer_retired,
        reuse,
        retired("verify_reuse"),
        retired("check_borrower"),
        retired("check_result"),
        retired("verify_result"),
        retired("check_slot"),
        retired("verify_slot"),
        retired("pass"),
    )
    require(
        not re.search(rf"PRF retire tid=0 sn=\d+ pc={pc('bad')}\b", trace),
        "Guest retired its failure signature",
    )
    print(
        f"tid=0 SAVE={save} retained {pc('caller_value')} at {slot}. "
        f"Borrower {borrower} retired on P{held}. First read {consumer} "
        f"waited with zero integer destinations and an empty FIFO. LEAVE {leave[1]} "
        f"returned P{callee_phys} to LOAD {load}. The store and later RMW "
        f"read P{callee_phys}, and the guest verified both values and the borrower."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--case", choices=("squash", "retire", "load"), default="squash"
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
        result = subprocess.run(
            [
                args.gem5,
                "--listener-mode=off",
                f"--outdir={args.outdir}",
                "--debug-flags=O3RegPressure,Rename,Commit,ROB,IQ,FreeList,LSQUnit",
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
    }
    opener = gzip.open if trace.suffix == ".gz" else open
    with opener(trace, "rt") as stream:
        if args.case in ("retire", "load"):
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
