# SPDX-License-Identifier: BSD-3-Clause
"""Check recovery at the boundary between an add's two explicit LOADs."""

import re

from check_dual import fifo_pop
from prefix_trace import (
    REG_READ,
    check_squash_returns,
    ordered,
    require,
)


def check_partial_recovery(events):
    """The second LOAD is retried; the first LOAD's mapping survives."""
    one, pc = events.one, events.pc("dual_read")
    loads = list(
        re.finditer(
            rf"PRF load-inject tid=0 sn=(\d+) owner=(\d+) pc={pc} "
            r"arch=(\d+) new=(\d+) addr=(0x[\da-f]+) free=(\d+)\b",
            events.text,
        )
    )
    require(
        len(loads) == events.text.count("PRF load-inject ") == 3
        and [m[3] for m in loads] == ["8", "9", "9"],
        "Expected the original s0/s1 pair and only one refetched s1 LOAD",
    )
    first, second, retry = loads
    owner, new_owner = second[2], retry[2]
    require(
        first[2] == owner
        and int(first[1]) + 2 == int(second[1]) + 1 == int(owner)
        and int(retry[1]) + 1 == int(new_owner)
        and int(owner) < int(retry[1]),
        "Unexpected LOAD/owner sequence",
    )
    pops, insertions = [], []
    for load in loads:
        sn, _, arch, phys, addr, free = load.groups()
        require(addr == events.pc(f"s{int(arch) - 8}_slot"), "Wrong slot")
        mapping = one(
            rf"PRF rename tid=0 sn={sn} pc={pc} arch={arch} "
            rf"old=-1 new={phys} free={free}\b"
        )
        pop = fifo_pop(events, mapping, phys)
        pops.append(pop)
        rob = one(rf"\[sn:{sn}\] Inserting PC \({pc}=>\S+ into ROB\.")
        insertions.append(rob)
        ordered(pop, mapping, load, rob)
    q0, q1, q1_new = (m[4] for m in loads)
    require(q0 not in (q1, q1_new), "s1 recovery overwrote surviving s0")
    results = []
    for load, value in ((first, "0x401"), (retry, "0x402")):
        sn, user, arch, phys, addr, _ = load.groups()
        result = one(
            rf"PRF load-result tid=0 sn={sn} phys={phys} addr={addr} "
            rf"value={value}\b"
        )
        retired = one(
            rf"PRF load-retire tid=0 sn={sn} owner={user} arch={arch} "
            rf"phys={phys} addr={addr}\b"
        )
        ordered(result, events.retired("dual_read", sn), retired)
        results.append(result)
    old_dest = one(
        rf"PRF rename tid=0 sn={owner} pc={pc} arch=5 old=(\d+) new=(\d+)\b"
    )
    require(old_dest[2] not in (q0, q1), "Old add overwrote a source")
    dest_pop = fifo_pop(events, old_dest, old_dest[2])
    old_rob = one(rf"\[sn:{owner}\] Inserting PC \({pc}=>\S+ into ROB\.")
    ordered(*insertions[:2], old_rob)
    undo = one(
        rf"PRF load-undo tid=0 sn={second[1]} arch=9 "
        rf"phys={q1} addr={second[5]}\b"
    )
    require(events.text.count("PRF load-undo ") == 1, "Extra LOAD rollback")
    require(
        not re.search(
            rf"PRF retire tid=0 sn=(?:{second[1]}|{owner})\b", events.text
        ),
        "The squashed second LOAD or its owner retired",
    )
    ordered(old_rob, undo, pops[2], retry)
    check_squash_returns(events, undo, pops[2], [pops[1], dest_pop])

    new_dest = one(
        rf"PRF rename tid=0 sn={new_owner} pc={pc} arch=5 "
        r"old=\d+ new=(\d+)\b"
    )
    require(new_dest[1] not in (q0, q1_new), "New add overwrote a source")
    fifo_pop(events, new_dest, new_dest[1])
    consumer = one(
        rf"PRF load-consumer tid=0 sn={new_owner} src=1 phys={q1_new}\b"
    )
    new_rob = one(rf"\[sn:{new_owner}\] Inserting PC \({pc}=>\S+ into ROB\.")
    ordered(insertions[2], new_rob)
    issue = one(
        rf"Thread 0: Issuing instruction PC \({pc}=>\S+ \[sn:{new_owner}\]"
    )
    execute = one(
        rf"Execute: Processing PC \({pc}=>\S+, \[tid:0\] "
        rf"\[sn:{new_owner}\]\.\n"
        rf"{REG_READ} {q0}, has data 0x401\n"
        rf"{REG_READ} {q1_new}, has data 0x402\n"
        rf"[^\n]*RegFile: Setting int register {new_dest[1]} to 0x803\b"
    )
    require(
        not re.search(
            rf"(?:Enqueue|Dequeue) integer P{q0}\b",
            events.text[pops[0].end() : execute.start()],
        ),
        "The retained s0 mapping crossed the free list",
    )
    ordered(retry, consumer, new_dest, issue)
    ordered(
        *results,
        issue,
        execute,
        events.retired("dual_read", new_owner),
        events.retired("pass"),
    )
    return first, second, retry


def check_dual_replay(events):
    first, second, retry = check_partial_recovery(events)
    one, pc = events.one, events.pc("dual_read")
    store = events.retired("replay_store")[1]
    faulting, owner = second[1], second[2]
    require(int(store) < int(first[1]), "Conflict store was not older")
    violation = one(
        rf"LDSTQ detected a violation\. Violator PC: \({pc}=>\S+ "
        rf"\[sn:{faulting}\], inst PC: \({events.pc('replay_store')}=>\S+ "
        rf"\[sn:{store}\]\. Addr is: {second[5]}\."
    )
    cutoff = one(
        rf"Squashing due to order violation \[sn:{faulting}\]\n"
        rf"[^\n]*Redirecting to PC \({pc}=>\S+\n"
        rf"[^\n]*Starting to squash within the ROB\.\n"
        rf"[^\n]*Squashing instructions until \[sn:{first[1]}\]"
    )
    early = events.find(
        rf"PRF load-result tid=0 sn={faulting} phys={second[4]} "
        rf"addr={second[5]} value=0x402\b",
        second.end(),
        violation.start(),
    )
    next_squash = events.text.find(
        "Starting to squash within the ROB.", cutoff.end(), retry.start()
    )
    stop = retry.start() if next_squash == -1 else next_squash
    squashes = [
        events.find(
            rf"Squashing instruction PC \({pc}=>\S+, seq num {sn}\.",
            cutoff.end(),
            stop,
        )
        for sn in (owner, faulting)
    ]
    ordered(second, early, violation, cutoff, *squashes, retry)
    retired = events.retired("dual_read", first[1])
    relation = "before" if retired.start() < cutoff.start() else "after"
    print(
        f"Store {store} conflicted with LOAD {faulting} at {second[5]}; "
        f"ROB retained s0 LOAD {first[1]} on P{first[4]}, which retired "
        f"{relation} the accepted squash. LOAD {retry[1]} alone restored s1; "
        f"refetched add {retry[2]} retired with 0x803."
    )
