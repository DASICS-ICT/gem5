# SPDX-License-Identifier: BSD-3-Clause
"""Check ownership, ready arbitration, replay and final scalar Load data."""

import gzip
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from prefix_trace import (
    RetirementTrace,
    ordered,
    require,
)
from save_capture import (
    check_save_data,
    save_permit_gate,
)


def matches(events, pattern, count):
    found = list(re.finditer(pattern, events.text))
    require(
        len(found) == count, f"Expected {count} {pattern}, got {len(found)}"
    )
    return found


def tick(event):
    text = event.string
    start = text.rfind("\n", 0, event.start()) + 1
    return int(text[start : text.index(":", start)])


def check_memory_gate(events, mode, save, owner, wait, grant, normal):
    """Prove both the producer edge and the order of the two wakeups."""
    one, pc = events.one, events.pc
    target = pc("borrower")
    require(wait[1] == "1", "Load base must be ready before MemDep insert")
    if mode == "barrier":
        producer = events.retired("barrier")[1]
        source = r"1 load barriers in flight"
    else:
        # The training violation associates the load PC with a store set.
        # On the measured pass its SAVE is the newest store at that PC.
        training = one(
            rf"creating a new one: (\d+) for load {target}, "
            rf"store {pc('training_store')}\b"
        )
        update = one(
            rf"Store {target} updated the LFST, SSID: {training[1]}\b"
        )
        producer = save
        source = (
            rf"Inst {target} with SSID {training[1]} had LFST inum of {save}\b"
        )
        reused = one(rf"save-reuse tid=0 sn={save} ")
        ordered(training, update, wait, grant, reused)

    # The dependency message omits the owner's SN. Limit it to this
    # dispatch, since SAVE has the same PC and may wait on the same fence.
    stop = events.find(r"Issue: Adding PC ", wait.end()).start()
    dispatch = events.text[wait.end() : stop]
    require(
        re.search(source, dispatch)
        and re.findall(r"Searching for producer \[sn:(\d+)\]", dispatch)
        == [producer]
        and "Producer found" in dispatch
        and f"is dependent on [sn:{producer}]" in dispatch,
        f"Load {owner} did not register producer {producer}",
    )
    # MemDepUnit wakes dependents before removing the completing producer.
    writeback = one(rf"Sending instructions to commit, \[sn:{producer}\]")
    wake = one(rf"Waking up a dependent inst, \[sn:{owner}\]")
    done = one(rf"Completed mem instruction PC \S+ \[sn:{producer}\]")
    ordered(wait, writeback, wake, normal, done)
    require(
        tick(writeback) == tick(wake) == tick(normal) == tick(done),
        "Memory wakeup did not match producer completion",
    )
    first, last = (normal, grant) if mode == "barrier" else (grant, normal)
    require(
        tick(wait) < tick(first) < tick(last),
        f"{mode}: expected distinct, ordered memory and SAVE wakeups",
    )
    return producer


def check(directory):
    label = directory.name
    kind, mode = label.split("-")
    bank, reg, dest = (
        ("FPR", "float", 4) if kind == "fpr" else ("PRF", "int", 12)
    )
    symbols = {
        name: int(value, 16)
        for value, _, name in (
            line.split()
            for line in (directory / "symbols").read_text().splitlines()
        )
    }
    log = (directory / "guest.log").read_text()
    require(
        "[OK] DASICS register protection:" in log, f"{label}: guest failed"
    )
    require(
        "because semi:ADP_Stopped_ApplicationExit." in log, "No guest exit"
    )
    with gzip.open(directory / "trace.gz", "rt") as stream:
        trace = stream.read()
    events = RetirementTrace(trace, symbols, 4, require_capture=True)
    pc, one, find = events.pc, events.one, events.find
    addr = hex(symbols["prf_hot_word" if mode == "cold" else "output_buffer"])
    slot = pc("save_address")
    target = pc("borrower")
    inject = one(
        rf"{bank} save-inject tid=0 sn=(\d+) owner=(\d+) pc={target} "
        r"phys=(\d+) gen=(\d+) need=1 free=0\b"
    )
    save, owner, held, gen = inject.groups()
    require(trace.count(" save-inject ") == 1, "Extra SAVE reservation")
    protect = one(rf"{bank} protect tid=0 sn={gen} arch=8 phys={held}\b")
    borrow = one(
        rf"{bank} borrow tid=0 sn={owner} pc={target} arch={dest} "
        rf"old=(\d+) new={held} gen={gen}\b"
    )
    ordered(protect, inject, borrow)
    base = find(
        r"Looking up integer arch reg 12, got phys reg (\d+) ",
        inject.end(),
        borrow.start(),
    )[1]
    if kind == "gpr":
        require(base == borrow[1] != held, "LD did not read its previous a2")
    dispatched = one(
        rf"Inserting load PC \({target}=>\S+, idx:(\d+) \[sn:{owner}\]"
    )
    lq = dispatched[1]
    wait = one(
        rf"{bank} borrow-wait tid=0 owner={owner} operands_ready=([01])"
    )
    resident = one(
        rf"{bank} save-resident tid=0 sn={save} owner={owner} arch=8 "
        rf"phys={held} gen={gen} addr={slot}\b"
    )
    saved = check_save_data(
        events,
        bank,
        save,
        held,
        target,
        int(slot, 16),
        symbols["prefix_caller_value"],
    )
    retired = one(rf"{bank} save-retire tid=0 sn={save} owner={owner}\b")
    save_permit_gate(events, bank, save, 8, retired, resident)
    grant = one(
        rf"{bank} borrow-release tid=0 save={save} owner={owner} "
        r"operands_ready=([01])"
    )
    ordered(borrow, dispatched, wait, grant)
    ordered(saved, retired)
    # Partial overlap re-enters MemDepUnit. A translation retry goes
    # directly to the IQ, without another MemDepUnit notification.
    normal = matches(
        events,
        rf"Adding instruction \[sn:{owner}\] to the ready list\.",
        2 if mode == "partial" else 1,
    )[0]
    if mode == "delay":
        require(wait[1] == grant[1] == "0", "Missing delayed base operand")
        wake = one(rf"Waking up a dependent instruction, \[sn:{owner}\]")
        ordered(grant, wake, normal)
    if mode == "ready":
        require(wait[1] == grant[1] == "1", "Base was not ready at dispatch")
        ordered(normal, grant)

    # Each attempt uses one IQ entry, the same original destination and LQ.
    attempts = 2 if mode in ("partial", "cold") else 1
    ready = matches(
        events,
        rf"putting it onto the ready list, PC \S+ opclass:\d+ \[sn:{owner}\]",
        attempts,
    )
    dependency = ""
    if mode in ("barrier", "storeset"):
        producer = check_memory_gate(
            events, mode, save, owner, wait, grant, normal
        )
        require(
            tick(ready[0]) == max(tick(normal), tick(grant)),
            "IQ admission must coincide with the later wakeup",
        )
        dependency = f"producer={producer} ready={tick(ready[0])} "
    issues = matches(
        events,
        rf"{bank} borrow-issue tid=0 owner={owner} phys={held}\b",
        attempts,
    )
    executions = matches(
        events, rf"Executing load PC \({target}=>\S+, \[sn:{owner}\]", attempts
    )
    ordered(normal, ready[0])
    ordered(grant, ready[0])
    for start, issue, execute in zip(ready, issues, executions):
        ordered(start, issue, execute)
    if mode == "partial":
        store = events.retired("store")[1]
        index = one(
            rf"Doing write to store idx (\d+), addr {addr} .*\[sn:{store}\]"
        )[1]
        reschedule = one(rf"Rescheduling mem inst \[sn:{owner}\]")
        partial = one(
            rf"Load-store forwarding mis-match\. Store idx {int(index)+1} to load addr {addr}\b"
        )
        replay = one(rf"Replaying mem instruction PC \S+ \[sn:{owner}\]")
        ordered(executions[0], reschedule, partial, replay, ready[1])
    if mode == "cold":
        defer = find(
            r"Execute: Delayed translation, deferring load\.",
            executions[0].end(),
            ready[1].start(),
        )
        require(
            "Execute: Processing PC"
            not in trace[executions[0].end() : defer.start()],
            "Delayed translation belongs to a different load",
        )
    read = rf"Read called, load idx: {lq}, store idx: \d+, storeHead: \d+ addr: {addr}\b"
    reads = matches(events, read, 2 if mode == "partial" else 1)
    if mode == "partial":
        ordered(executions[0], reads[0], reschedule)

    # Only the ordinary data response may publish the borrower's result.
    access = rf"tid=0 sn={owner} pc={target} addr={addr} size=8\b"
    send = one(rf"PRF send {access}")
    response = one(rf"PRF response {access}")
    require(
        not re.search(rf"save-forward tid=0 save=\d+ load={owner}\b", trace),
        "A regular Load used private SAVE forwarding",
    )
    result = pc("result")
    wb = one(rf"RegFile: Setting {reg} register {held} to {result}\b")
    completed = one(rf"Completing mem instruction PC: \S+ \[sn:{owner}\]")
    consumer = events.retired("consumer")
    wake = one(rf"Waking up a dependent instruction, \[sn:{consumer[1]}\]")
    # The consumer store is also reported by MemDepUnit. A cold output
    # page can defer that same store after its first IQ issue.
    use = find(rf"Thread 0: Issuing instruction PC \S+ \[sn:{consumer[1]}\]")
    owner_retired = events.retired("borrower", owner)
    ordered(
        executions[-1], reads[-1], send, response, wb, completed, wake, use
    )
    require(
        not re.search(
            rf"RegFile: Setting {reg} register {held} ",
            trace[borrow.end() : wb.start()],
        ),
        "Borrowed register written before the successful response",
    )
    ordered(retired, owner_retired, consumer, events.retired("leave"))
    ordered(completed, owner_retired)
    ordered(use, consumer)
    restore = one(
        rf"{bank} load-inject tid=0 sn=(\d+) owner=(\d+) pc={pc('first_read')} "
        rf"arch=8 new=(\d+) addr={slot}\b"
    )
    load, user, dest = restore.groups()
    require(events.rob_prefixes == [save, load], "Unexpected prefix at replay")
    restored = one(
        rf"{bank} load-result tid=0 sn={load} phys={dest} addr={slot} "
        rf"value={pc('caller_value')}\b"
    )
    ordered(
        restore,
        restored,
        events.retired("first_read", user),
        events.retired("pass"),
    )

    print(
        f"PASS {label} SAVE={save} owner={owner} base=P{base} {reg}=P{held} "
        f"LQ={lq} value={result} normal={tick(normal)} grant={tick(grant)} "
        f"{dependency}issues={list(map(tick, issues))} "
        f"wb={tick(wb)} restored={pc('caller_value')}"
    )


if __name__ == "__main__":
    check(Path(sys.argv[1]))
