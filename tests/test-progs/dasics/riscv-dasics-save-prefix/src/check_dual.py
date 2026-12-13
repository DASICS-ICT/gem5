# SPDX-License-Identifier: BSD-3-Clause
"""Follow two protected caller values through SAVE, LEAVE and lazy LOAD."""

import re
from collections import deque

from prefix_trace import (
    INTEGER_FIFO,
    REG_READ,
    ordered,
    require,
)
from save_capture import (
    SaveExecutions,
    save_permit_gate,
)


def check_saves(events):
    one, pc = events.one, events.pc
    leave = events.retired("leave")[1]
    requests = list(
        re.finditer(
            r"PRF save-inject tid=0 sn=(\d+) owner=(\d+) pc=(0x[\da-f]+) "
            r"phys=(\d+) gen=(\d+) need=1 free=0\b",
            events.text,
        )
    )
    require(len(requests) == 2, "Expected two SAVE requests")
    # Both captures can occur before either SAVE retires. Track concurrent
    # executions by sequence number, including their translation retries.
    if events.require_capture or "PRF save-capture " in events.text:
        executions = SaveExecutions()
        saves = {int(request[1]) for request in requests}
        for line in events.text.splitlines():
            executions.observe(line, saves)
    else:
        executions = None
    previous_borrower = None
    generation = requests[0][5]
    for index, request in enumerate(requests):
        arch = 8 + index
        slot = pc(f"s{index}_slot")
        value = hex(0x401 + index)
        save, owner, borrower_pc, physical, gen = request.groups()
        require(gen == generation, "SAVEs belong to different protections")
        require(
            events.symbols["prefix_pressure_begin"]
            <= int(borrower_pc, 16)
            < events.symbols["prefix_pressure_end"],
            "Borrowing instruction is outside the pressure region",
        )
        protected = one(
            rf"PRF protect tid=0 sn={gen} arch={arch} phys={physical}\b"
        )
        held = one(rf"PRF hold tid=0 sn=\d+ arch={arch} phys={physical}\b")
        store = one(rf"PRF save-sq tid=0 sn={save} va={slot} data={value}\b")
        if executions is not None:
            executions.check(
                int(save),
                "PRF",
                int(physical),
                int(borrower_pc, 0),
                (int(slot, 0), int(value, 0)),
                expected_pa=int(slot, 0),
            )
        saved = one(rf"PRF save-retire tid=0 sn={save} owner={owner}\b")
        backed = one(
            rf"PRF save-resident tid=0 sn={save} owner={owner} "
            rf"arch={arch} phys={physical} gen={gen} addr={slot}\b"
        )
        permit = one(rf"PRF borrow-release tid=0 save={save} owner={owner}\b")
        issue = one(rf"PRF borrow-issue tid=0 owner={owner} phys={physical}\b")
        borrower = one(rf"PRF retire tid=0 sn={owner} pc={borrower_pc}\b")
        handoff = one(
            rf"PRF leave-slot tid=0 sn={leave} arch={arch} "
            rf"old=\d+ addr={slot}\b"
        )
        commit = one(
            rf"PRF slot-commit tid=0 sn={leave} arch={arch} addr={slot}\b"
        )
        ordered(protected, held, request, store, saved)
        gate = save_permit_gate(events, "PRF", save, arch, saved, backed)
        ordered(request, gate)
        ordered(backed, handoff, commit)
        ordered(saved, borrower)
        ordered(gate, permit, issue, borrower)
        if previous_borrower:
            ordered(previous_borrower, borrower)
        previous_borrower = borrower
    require(events.text.count("PRF save-retire ") == 2, "Extra SAVE committed")
    require(
        events.text.count("PRF borrow-release ") == 2
        and events.text.count("PRF borrow-issue ") == 2,
        "Expected exactly one release and one issue per borrower",
    )
    return requests[0]


def fifo_pop(events, mapping, physical):
    # Each Rename iteration sends at most one new operation. Only a normal
    # FIFO dequeue can supply either a reloaded value or the ADD destination.
    start = events.text.rfind(
        "[tid:0] Sending instructions to IEW.", 0, mapping.start()
    )
    require(start >= 0, "Missing Rename allocation window")
    pops = [
        m
        for m in INTEGER_FIFO.finditer(events.text, start, mapping.start())
        if m[1] == "Dequeue"
    ]
    require(
        len(pops) == 1 and pops[0][2] == physical,
        f"Mapping was not allocated by an ordinary FIFO pop of P{physical}",
    )
    return pops[0]


def check_add(events, name, *, same=False, committed=True):
    one, pc = events.one, events.pc(name)
    loads = list(
        re.finditer(
            rf"PRF load-inject tid=0 sn=(\d+) owner=(\d+) pc={pc} "
            r"arch=(\d+) new=(\d+) addr=(0x[\da-f]+) free=(\d+)\b",
            events.text,
        )
    )
    arches = [8] if same else [8, 9]
    require(
        [int(m[3]) for m in loads] == arches,
        f"{name}: expected exactly one LOAD per distinct memory source",
    )
    owner = loads[0][2]
    pops, results, robs = [], [], []
    qs = []
    for i, (arch, load) in enumerate(zip(arches, loads)):
        sn, phys = load[1], load[4]
        slot = events.pc(f"s{arch - 8}_slot")
        require(
            load[2] == owner
            and int(sn) == int(owner) - len(loads) + i
            and load[5] == slot,
            f"{name}: wrong LOAD owner, position or slot",
        )
        mapping = one(
            rf"PRF rename tid=0 sn={sn} pc={pc} arch={arch} "
            rf"old=-1 new={phys} free={load[6]}\b"
        )
        pops.append(fifo_pop(events, mapping, phys))
        qs.append(phys)
        result = one(
            rf"PRF load-result tid=0 sn={sn} phys={phys} "
            rf"addr={slot} value={0x401 + i:#x}\b"
        )
        rob = one(rf"\[sn:{sn}\] Inserting PC \({pc}=>\S+ into ROB\.")
        results.append(result)
        robs.append(rob)
        ordered(pops[-1], mapping, load)
        if committed:
            retired = one(
                rf"PRF load-retire tid=0 sn={sn} owner={owner} "
                rf"arch={arch} phys={phys} addr={slot}\b"
            )
            ordered(result, retired, events.retired(name, owner))
    require(
        len(set(qs)) == len(qs),
        "Distinct loaded values share a physical register",
    )
    if same:
        qs = qs * 2
    owner_rob = one(rf"\[sn:{owner}\] Inserting PC \({pc}=>\S+ into ROB\.")
    ordered(*robs, owner_rob)
    dest = one(
        rf"PRF rename tid=0 sn={owner} pc={pc} arch=5 old=(\d+) new=(\d+)\b"
    )
    r = dest[2]
    require(
        r not in qs and r != dest[1], "ADD reused a live physical register"
    )
    pops.append(fifo_pop(events, dest, r))
    for i, phys in enumerate(qs):
        source = one(
            rf"PRF load-consumer tid=0 sn={owner} src={i} phys={phys} ready=([01])\b"
        )
        ordered(loads[-1], source, dest)
        if source.start() < results[0 if same else i].start():
            require(source[1] == "0", "Source marked ready before LOAD result")
    issue = events.find(
        rf"Thread 0: Issuing instruction PC \({pc}=>\S+ \[sn:{owner}\]"
    )
    for result in results:
        ordered(result, issue)
    execute = one(
        rf"Execute: Processing PC \({pc}=>\S+, \[tid:0\] \[sn:{owner}\]\.\n"
        rf"{REG_READ} {qs[0]}, has data 0x401\n"
        rf"{REG_READ} {qs[1]}, has data {0x401 if same else 0x402:#x}\n"
        rf"[^\n]*RegFile: Setting int register {r} to {0x802 if same else 0x803:#x}\b"
    )
    ordered(dest, issue, execute)
    if committed:
        ordered(execute, events.retired(name, owner), events.retired("pass"))
    return dict(
        owner=owner, loads=loads, pops=pops, dest=dest, execute=execute
    )


def check_progress(events, anchor, add, initial):
    owner = add["owner"]
    loads, pops = add["loads"], add["pops"]
    first = loads[0]
    pc = events.pc("dual_read")

    def wait_for(arch, start, stop):
        pattern = rf"PRF load-wait tid=0 sn={owner} pc={pc} arch={arch} addr=\S+ dests=1 need=1 free=0\b"
        return re.compile(pattern).search(events.text, start, stop)

    stalled = wait_for(8, anchor.end(), pops[0].start())
    require(
        bool(stalled) == (initial == 0), "Unexpected first free-list request"
    )
    if initial == 1:
        require(
            first[6] == "0" and wait_for(9, first.end(), pops[1].start()),
            "Expected Q0 to use the last entry and Q1 to wait",
        )
    positions = {m.start(): i for i, m in enumerate(pops)}
    recovered = []
    free = deque()
    # The first SAVE establishes an empty queue. Rebuild actual FIFO state
    # from that point to identify the enqueue that supplied each destination.
    checkpoint = stalled.start() if stalled else pops[0].start()
    checked = False
    for move in INTEGER_FIFO.finditer(
        events.text, anchor.end(), add["dest"].end()
    ):
        if not checked and move.start() >= checkpoint:
            require(
                len(free) == initial,
                f"Expected {initial} free entries on first request",
            )
            checked = True
        if move[1] == "Enqueue":
            free.append(move)
        else:
            require(
                free and free[0][2] == move[2], "Integer FIFO order mismatch"
            )
            origin = free.popleft()
            if move.start() in positions:
                index = positions[move.start()]
                if index < len(loads):
                    require(
                        len(free) == int(loads[index][6]),
                        "LOAD free count mismatch",
                    )
                line = events.text.rfind("\n", 0, origin.start()) + 1
                prior = events.text.rfind("\n", 0, line - 1) + 1
                returned = events.text[prior:line]
                leave = re.search(
                    rf"PRF leave-slot-retire tid=0 sn=(\d+) arch=(\d+) old={move[2]}\b",
                    returned,
                )
                writer = re.search(
                    rf"Retiring rename of reg {move[2]} \(integer\), \[sn:(\d+)\]",
                    returned,
                )
                require(leave or writer, f"Unidentified return of P{move[2]}")
                feedback = leave or writer
                retired = events.one(
                    rf"PRF retire tid=0 sn={feedback[1]} pc=\S+"
                )
                require(
                    int(feedback[1]) < int(owner),
                    "Register freed by a younger instruction",
                )
                ordered(retired, origin, move)
                source = f"LEAVE x{leave[2]}" if leave else "older writer"
                recovered.append(f"P{move[2]} ({source}, sn={feedback[1]})")
    require(checked and len(recovered) == 3, "Missing Q0/Q1/R allocation")
    print(
        f"First request free={initial}; Q0, Q1, R came from {', '.join(recovered)}. "
        f"ADD {owner} retired with 0x803."
    )


def check_dual(events, case):
    anchor = check_saves(events)
    if case == "dual-load-fault":
        from check_dual_fault import check_fault_recovery

        check_fault_recovery(events)
        return
    if case == "dual-load-replay":
        from check_dual_replay import check_dual_replay

        check_dual_replay(events)
        return
    same = case == "dual-load-same"
    right = check_add(events, "dual_read", same=same)
    if case == "dual-load-squash":
        from check_dual_rollback import check_dual_rollback

        wrong = check_add(events, "wrong_read", committed=False)
        check_dual_rollback(events, wrong, right)
    elif same:
        overwrite = events.retired("overwrite")
        one = events.one
        replaced = one(
            rf"PRF slot-overwrite tid=0 sn={overwrite[1]} arch=9 new=\d+\b"
        )
        ordered(
            replaced, overwrite, events.retired("dual_read", right["owner"])
        )
        print(
            f"Pure s1 overwrite, one LOAD for both ADD sources; result 0x802."
        )
    else:
        check_progress(events, anchor, right, int(case[-1]))
    expected = {"dual-load-same": 1, "dual-load-squash": 4}.get(case, 2)
    require(
        events.text.count("PRF load-inject ") == expected,
        "Unexpected LOAD injection",
    )
