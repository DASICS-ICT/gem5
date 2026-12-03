# SPDX-License-Identifier: BSD-3-Clause
"""Check typed restoration of FMA and scalar-store operands."""

import re
from collections import deque

from fpr_trace import check_spills
from prefix_trace import (
    ordered,
    require,
    rob_squash_window,
)


def fifo_pop(events, bank, phys, rename):
    start = events.text.rfind(
        "[tid:0] Sending instructions to IEW.", 0, rename.start()
    )
    require(start >= 0, "Missing Rename iteration")
    queue = "float" if bank == "FPR" else "integer"
    matches = list(
        re.compile(rf"Dequeue {queue} P(\d+)\b").finditer(
            events.text, start, rename.start()
        )
    )
    require(
        len(matches) == 1 and matches[0][1] == phys,
        f"Expected a {queue} FIFO allocation of P{phys}",
    )
    return matches[0]


def check_consumer(events, name, operands, slots, *, store=False, commit=True):
    pc = events.pc(name)
    loads = list(
        re.finditer(
            rf"(FPR|PRF) load-inject tid=0 sn=(\d+) owner=(\d+) pc={pc} "
            r"arch=(\d+) new=(\d+) addr=(0x[\da-f]+) free=(\d+)\b",
            events.text,
        )
    )
    unique = list(dict.fromkeys(operands))
    require(len(loads) == len(unique), f"{name}: wrong number of LOADs")
    owner = loads[0][3]
    phys = {}
    pops, robs, results = [], [], []
    for index, (key, load) in enumerate(zip(unique, loads)):
        bank, arch = key
        slot, value = slots[key]
        sn, q = load[2], load[5]
        require(
            (load[1], int(load[4])) == key
            and int(load[6], 16) == slot
            and load[3] == owner
            and int(sn) == int(owner) - len(unique) + index,
            f"{name}: wrong bank, slot, owner or prefix order",
        )
        mapping = events.one(
            rf"{bank} rename tid=0 sn={sn} pc={pc} arch={arch} old=-1 new={q} free={load[7]}\b"
        )
        pops.append(fifo_pop(events, bank, q, mapping))
        result = events.one(
            rf"{bank} load-result tid=0 sn={sn} phys={q} addr={slot:#x} value={value:#x}\b"
        )
        rob = events.one(rf"\[sn:{sn}\] Inserting PC \({pc}=>\S+ into ROB\.")
        ordered(pops[-1], mapping, load, rob)
        if commit:
            retirement = events.one(
                rf"{bank} load-retire tid=0 sn={sn} owner={owner} arch={arch} phys={q} addr={slot:#x}\b"
            )
            ordered(result, retirement, events.retired(name, owner))
        phys[key] = q
        robs.append(rob)
        results.append(result)
    require(
        len({(bank, q) for (bank, _), q in phys.items()}) == len(unique),
        "Distinct values share the same bank and physical register",
    )
    ordered(
        *robs,
        events.one(rf"\[sn:{owner}\] Inserting PC \({pc}=>\S+ into ROB\."),
    )
    require(
        not re.search(rf"(?:PRF|FPR) borrow tid=0 sn={owner}\b", events.text),
        "Recovery owner borrowed a destination",
    )
    issued = rf"Thread 0: Issuing instruction PC \({pc}=>\S+ \[sn:{owner}\]"
    issue = events.find(issued) if store else events.one(issued)
    reads = ""
    for i, key in enumerate(operands):
        bank, arch = key
        q = phys[key]
        source = events.one(
            rf"{bank} load-consumer tid=0 sn={owner} src={i} phys={q} ready=[01]\b"
        )
        ordered(loads[-1], source, issue)
        ordered(results[unique.index(key)], issue)
        access = (
            f"float register {q} has"
            if bank == "FPR"
            else f"int register {q}, has"
        )
        reads += (
            rf"[^\n]*RegFile: Access to {access} data {slots[key][1]:#x}\n"
        )
    if store:
        slot = slots[("PRF", 8)][1]
        sq = events.one(
            rf"Inserting store PC \({pc}=>\S+, idx:(\d+) \[sn:{owner}\]"
        )
        attempt = rf"Executing store PC \({pc}=>\S+ \[sn:{owner}\]\n{reads}"
        execute = events.one(
            rf"{attempt}[^\n]*Doing write to store idx {sq[1]}, addr {slot:#x} "
            rf"[^\n]*\[sn:{owner}\]"
        )
        # Translation may defer a store and return it to the ready queue.
        # Exactly one attempt must deliver these operands to its SQ entry.
        accepted = events.one(
            rf"Doing write to store idx \d+, addr \S+ [^\n]*\[sn:{owner}\]"
        )
        require(accepted.end() == execute.end(), "Unmatched store-queue data")
        issues = list(re.finditer(issued, events.text))
        for current, following in zip(issues, issues[1:]):
            events.find(
                rf"{attempt}[^\n]*Execute: Delayed translation, deferring store\.",
                current.end(),
                following.start(),
            )
        ordered(sq, issues[-1], execute)
        dest = None
    else:
        dest = events.one(
            rf"FPR rename tid=0 sn={owner} pc={pc} arch=3 old=(\d+) new=(\d+)\b"
        )
        require(
            dest[2] != dest[1] and dest[2] not in phys.values(),
            "FMA result aliases a live value",
        )
        pops.append(fifo_pop(events, "FPR", dest[2], dest))
        expected = events.pc("result_value")
        execute = events.one(
            rf"Execute: Processing PC \({pc}=>\S+, \[tid:0\] \[sn:{owner}\]\.\n"
            rf"{reads}[^\n]*RegFile: Setting float register {dest[2]} to {expected}\b"
        )
    ordered(issue, execute)
    if commit:
        ordered(execute, events.retired(name, owner), events.retired("pass"))
    return loads, owner, pops, dest, execute


def check_rollback(events, wrong, right):
    loads, owner, pops, dest, execute = wrong
    split = events.retired("branch")[1]
    branch = events.one(
        rf"\[tid:0\] Squashing due to branch mispred PC:{events.pc('branch')} \[sn:({split})\]"
    )
    ordered(execute, branch)
    start, end = rob_squash_window(events, branch)
    for sn in [owner, *(load[2] for load in reversed(loads))]:
        victim = events.find(
            rf"Squashing instruction PC \({events.pc('wrong_read')}=>\S+, seq num {sn}\.",
            start,
            end,
        )
        start = victim.end()
        require(
            not re.search(rf"PRF retire tid=0 sn={sn}\b", events.text),
            f"Wrong-path SN {sn} retired",
        )
    request = events.one(
        rf"(?m)^ *(\d+): (\S+): \[tid:0\] \[squash sn:{split}\] Squashing instructions\."
    )
    prefix = rf"(?m)^ *{request[1]}: {re.escape(request[2])}: "
    recover = right[2][0]
    undo = events.find(
        rf"{prefix}\[tid:0\] Removing history entry with sequence number {owner} "
        rf"\(archReg: 3 \([^)]+\), newPhysReg: {dest[2]}, prevPhysReg: {dest[1]}\)\.",
        request.end(),
        recover.start(),
    )
    for load in reversed(loads):
        undo = events.find(
            rf"{prefix}FPR load-undo tid=0 sn={load[2]} arch={load[4]} phys={load[5]} addr={load[6]}\b",
            undo.end(),
            recover.start(),
        )
    cleanup = events.find(
        r"^ *(\d+): \S+: \[tid:0\] Freeing phys regs of misspeculated instructions\."
        r"(?:\n *\1: \S+: Enqueue (?:float|integer) P\d+\b)*",
        undo.end(),
        recover.start(),
    )
    for pop in pops:
        moves = re.compile(rf"(Enqueue|Dequeue) float P{pop[1]}\b").finditer(
            events.text, pop.end()
        )
        returned = next(moves, None)
        require(
            returned
            and returned[1] == "Enqueue"
            and cleanup.start() < returned.start() < cleanup.end(),
            f"F{pop[1]} was not returned by this squash",
        )
        reuse = next(moves, None)
        require(
            reuse is None or reuse[1] == "Dequeue",
            f"Duplicate return of F{pop[1]}",
        )
    require(
        right[3][1] == dest[1],
        "Refetched FMA got the wrong previous fd mapping",
    )


def check_float_progress(events, right, initial):
    loads, owner, pops, dest, _ = right
    first = loads[0]

    def waited(arch, start, stop):
        return re.compile(
            rf"FPR load-wait tid=0 sn={owner} pc={events.pc('consumer')} "
            rf"arch={arch} addr=\S+ dests=1 need=1 free=0\b"
        ).search(events.text, start, stop)

    waiting = waited(8, 0, pops[0].start())
    require(
        bool(waiting) == (initial == 0),
        f"Expected first floating request with free={initial}",
    )
    if initial == 1:
        require(
            first[7] == "0" and waited(9, first.end(), pops[1].start()),
            "Expected first LOAD to consume the last FPR, then wait on fs1",
        )
    # Start with the known empty FP FIFO at the first exhausted allocation.
    anchor = events.find(r"FPR save-inject tid=0 [^\n]* need=1 free=0\b")
    checkpoint = waiting.start() if waiting else pops[0].start()
    did_check = False
    free = deque()
    origins = []
    needed = {p.start(): i for i, p in enumerate(pops)}
    for move in re.compile(r"(Enqueue|Dequeue) float P(\d+)\b").finditer(
        events.text, anchor.end(), dest.end()
    ):
        if not did_check and move.start() >= checkpoint:
            require(
                len(free) == initial, "FP FIFO depth at first request differs"
            )
            did_check = True
        if move[1] == "Enqueue":
            free.append(move)
            continue
        require(free and free[0][2] == move[2], "Floating FIFO order mismatch")
        origin = free.popleft()
        if move.start() not in needed:
            continue
        index = needed[move.start()]
        if index < len(loads):
            require(
                len(free) == int(loads[index][7]),
                "FP LOAD depth after allocation differs",
            )
        line = events.text.rfind("\n", 0, origin.start()) + 1
        begin = events.text.rfind("\n", 0, line - 1) + 1
        previous = events.text[begin:line]
        leave = re.search(
            rf"FPR leave-slot-retire tid=0 sn=(\d+) arch=(\d+) old={move[2]}\b",
            previous,
        )
        write = re.search(
            rf"Retiring rename of reg {move[2]} \(floating_point\), \[sn:(\d+)\]",
            previous,
        )
        reason = leave or write
        require(
            reason and int(reason[1]) < int(owner),
            f"Missing older owner of F{move[2]}",
        )
        retired = events.one(rf"PRF retire tid=0 sn={reason[1]} pc=\S+")
        ordered(retired, origin, move)
        origins.append(
            f"F{move[2]} ({'LEAVE' if leave else 'older write'} {reason[1]})"
        )
    require(
        did_check and len(origins) == 4,
        "Missing ordinary allocation for three sources and fd",
    )
    print(f"First request free={initial}; Q0/Q1/Q2/R: {', '.join(origins)}.")


def check_fpr_multi(events, case):
    mixed = case == "fpr-mixed-fsd"
    same = case == "fpr-fma-same"
    slots = {
        ("FPR", n): (
            events.symbols[f"prefix_f{n}_slot"],
            events.symbols[f"prefix_f{n}_value"],
        )
        for n in ((8,) if mixed else (8, 9, 18))
    }
    if mixed:
        slots["PRF", 8] = (
            events.symbols["prefix_x8_slot"],
            events.symbols["prefix_mixed_address"],
        )
    check_spills(events, slots)
    if case == "fpr-fma-replay":
        from check_fpr_replay import check_fpr_replay

        check_fpr_replay(events)
        return
    operands = (
        [("PRF", 8), ("FPR", 8)]
        if mixed
        else [("FPR", 8), ("FPR", 9), ("FPR", 8 if same else 18)]
    )
    right = check_consumer(events, "consumer", operands, slots, store=mixed)
    if same:
        overwrite = events.retired("overwrite")
        ordered(
            events.one(
                rf"FPR slot-overwrite tid=0 sn={overwrite[1]} arch=18 new=\d+\b"
            ),
            overwrite,
            events.retired("consumer", right[1]),
        )
        ordered(
            events.retired("consumer", right[1]),
            events.retired("invalid_fma"),
            events.retired("pass"),
        )
    if case == "fpr-fma-squash":
        wrong = check_consumer(
            events, "wrong_read", operands, slots, commit=False
        )
        check_rollback(events, wrong, right)
    expected = len(set(operands)) * (2 if case == "fpr-fma-squash" else 1)
    require(
        len(re.findall(r"(?:PRF|FPR) load-inject ", events.text)) == expected,
        "Extra recovery LOAD",
    )
    if case in ("fpr-fma-free0", "fpr-fma-free1"):
        check_float_progress(events, right, int(case[-1]))
    print(
        f"{case}: {len(slots)} trusted slots; {expected} recovery LOADs; "
        f"guest {right[1]} retired with {events.pc('result_value')}."
    )
