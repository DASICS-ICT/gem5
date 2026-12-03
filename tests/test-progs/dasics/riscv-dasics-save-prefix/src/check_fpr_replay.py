# SPDX-License-Identifier: BSD-3-Clause
"""Follow a store-order replay of only the final FMA recovery load."""

import re

from prefix_trace import (
    ordered,
    require,
)


def check_fpr_replay(events):
    pc = events.pc("consumer")
    loads = list(
        re.finditer(
            rf"FPR load-inject tid=0 sn=(\d+) owner=(\d+) pc={pc} "
            r"arch=(\d+) new=(\d+) addr=(0x[\da-f]+)\b",
            events.text,
        )
    )
    require(
        len(loads) == 4 and [m[3] for m in loads] == ["8", "9", "18", "18"],
        "Expected the original FMA triple and one refetched f18 recovery",
    )
    first, second, third, retry = loads
    owner, new_owner = int(third[2]), int(retry[2])
    require(
        all(
            int(m[1]) == owner - 3 + i and int(m[2]) == owner
            for i, m in enumerate(loads[:3])
        )
        and int(retry[1]) == new_owner - 1
        and new_owner > owner,
        "Wrong FMA prefix or owner sequence",
    )

    results, robs = [], []
    for m in loads:
        sn, _, arch, q, slot = m.groups()
        require(slot == events.pc(f"f{arch}_slot"), "Wrong FPR backup slot")
        value = events.pc(f"f{arch}_value")
        results.append(
            events.one(
                rf"FPR load-result tid=0 sn={sn} phys={q} addr={slot} value={value}\b"
            )
        )
        robs.append(
            events.one(rf"\[sn:{sn}\] Inserting PC \({pc}=>\S+ into ROB\.")
        )
        ordered(m, robs[-1])
    ordered(
        *robs[:3],
        events.one(rf"\[sn:{owner}\] Inserting PC \({pc}=>\S+ into ROB\."),
    )

    store = events.retired("replay_store")[1]
    require(
        int(store) < int(first[1]), "The conflict store must predate all LOADs"
    )
    violation = events.one(
        rf"LDSTQ detected a violation\. Violator PC: \({pc}=>\S+ "
        rf"\[sn:{third[1]}\], inst PC: \({events.pc('replay_store')}=>\S+ "
        rf"\[sn:{store}\]\. Addr is: {third[5]}\."
    )
    cutoff = events.one(
        rf"Squashing due to order violation \[sn:{third[1]}\]\n"
        rf"[^\n]*Redirecting to PC \({pc}=>\S+\n"
        r"[^\n]*Starting to squash within the ROB\.\n"
        rf"[^\n]*Squashing instructions until \[sn:{second[1]}\]"
    )
    ordered(results[2], violation, cutoff)
    start = cutoff.end()
    next_request = events.text.find(
        "Starting to squash within the ROB.", start, retry.start()
    )
    stop = retry.start() if next_request < 0 else next_request
    for sn in (owner, third[1]):
        removed = events.find(
            rf"Squashing instruction PC \({pc}=>\S+, seq num {sn}\.",
            start,
            stop,
        )
        start = removed.end()
        require(
            not re.search(rf"PRF retire tid=0 sn={sn}\b", events.text),
            "Discarded operation retired",
        )
    undo = events.one(
        rf"FPR load-undo tid=0 sn={third[1]} arch=18 phys={third[4]} addr={third[5]}\b"
    )
    require(
        events.text.count("FPR load-undo ") == 1,
        "Unexpected recovery rollback",
    )
    ordered(
        cutoff,
        undo,
        retry,
        robs[3],
        events.one(rf"\[sn:{new_owner}\] Inserting PC \({pc}=>\S+ into ROB\."),
    )

    issue = events.one(
        rf"Thread 0: Issuing instruction PC \({pc}=>\S+ \[sn:{new_owner}\]"
    )
    dest = events.one(
        rf"FPR rename tid=0 sn={new_owner} pc={pc} arch=3 old=\d+ new=(\d+)\b"
    )
    surviving = [first, second, retry]
    qs = [m[4] for m in surviving]
    require(
        len({*qs, dest[1]}) == 4,
        "FMA source/destination mappings overlap",
    )
    reads = "".join(
        rf"[^\n]*RegFile: Access to float register {m[4]} has data "
        rf"{events.pc(f'f{m[3]}_value')}\n"
        for m in surviving
    )
    execute = events.one(
        rf"Execute: Processing PC \({pc}=>\S+, \[tid:0\] "
        rf"\[sn:{new_owner}\]\.\n{reads}"
        rf"[^\n]*RegFile: Setting float register {dest[1]} to {events.pc('result_value')}\b"
    )
    committed = []
    for m, result in zip(surviving, (results[0], results[1], results[3])):
        sn, user, arch, q, slot = m.groups()
        committed.append(
            events.one(
                rf"FPR load-retire tid=0 sn={sn} owner={user} "
                rf"arch={arch} phys={q} addr={slot}\b"
            )
        )
        ordered(result, issue)
        ordered(result, committed[-1])
    for m in (first, second):
        require(
            not re.search(
                rf"(?:Enqueue|Dequeue) float P{m[4]}\b",
                events.text[m.end() : execute.start()],
            ),
            "Retained floating source crossed the free list",
        )
    ordered(
        issue,
        execute,
        events.retired("consumer", new_owner),
        events.retired("pass"),
    )
    ordered(*committed, events.retired("consumer", new_owner))
    relation = [
        "before" if m.start() < cutoff.start() else "after"
        for m in committed[:2]
    ]
    print(
        f"Store {store} replayed LOAD {third[1]} at {third[5]}. ROB retained "
        f"{first[1]}/{second[1]} (retired {relation[0]}/{relation[1]} the cutoff). "
        f"Only LOAD {retry[1]} was regenerated. FMA {new_owner} retired with 3.5."
    )
