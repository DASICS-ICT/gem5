# SPDX-License-Identifier: BSD-3-Clause
import configparser
import re

from mainsort import (
    BUDGET,
    DATA,
    FILES,
    HERE,
    eq,
    read,
    require,
    rows,
    save,
)


def check_case(dataset, mode):
    case = HERE / dataset / mode
    ref = HERE / dataset / "qemu"
    work = case / "work"
    info = read(
        HERE
        / "guest"
        / ("sw.markers.json" if mode == "sw" else "hw.markers.json")
    )
    symbols = info["markers"]
    m = read(case / "manifest.json")
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(case / "m5out/config.ini")
    cpu = cfg["system.cpu"]
    sw = mode == "sw"
    limit = BUDGET[mode]
    require(
        [
            cpu.getint(k)
            for k in (
                "numThreads",
                "numROBEntries",
                "numPhysIntRegs",
                "numPhysFloatRegs",
                "dasicsNumBorrowCandidates",
                "dasicsIntLoanBudget",
            )
        ]
        == [1, 96, 128, 160, 31, limit],
        "CPU parameters mismatch",
    )
    require(
        cpu.getboolean("dasicsSaveProbe") == (not sw)
        and cfg[cpu["clk_domain"]].getint("clock") == 500
        and cfg["system.workload"].getboolean("dasics_init"),
        "profile/clock/DASICS mismatch",
    )
    require(
        cfg["system.cpu.workload"]["executable"] == m["elf"]
        and m["elf"] == str(HERE / "guest" / ("sw.elf" if sw else "hw.elf")),
        "Wrong executable",
    )
    require(
        (case / "guest.exit").read_text().strip() == "0", "simulator failed"
    )
    logs = (case / "gem5.log").read_text()
    ends = re.findall(
        r"^Exiting @ tick (\d+) because exiting with last active thread context\. Guest exit code: 0$",
        logs,
        re.M,
    )
    require(len(ends) == 1, "Missing normal guest termination")
    last = int(ends[0])
    meta = read(ref / "verification.json")
    require(
        meta["official_output_match"]
        and meta["first_call"]["argv"] == list(DATA[dataset][:2]),
        "QEMU call mismatch",
    )
    require(
        f"mainSort returned n={meta['first_call']['nblock']} verb=0"
        in (work / "stdout").read_text(),
        "Guest checked-exit marker absent",
    )
    require((work / "stderr").stat().st_size == 0, "Guest error output")
    for filename in FILES:
        require(
            eq(ref / "after" / filename, work / filename),
            f"QEMU buffer mismatch: {filename}",
        )
    events = rows(case / "m5out/committed.csv")
    markers = {}
    for e in events:
        if e["kind"] == "marker":
            label = e["label"]
            require(
                label not in markers and int(e["pc"], 0) == symbols[label],
                "Repeated or invalid gate marker",
            )
            markers[label] = e
    require(
        set(markers) == set(symbols),
        f"Missing gate markers {set(symbols)-set(markers)}",
    )
    ordered = (
        ["start", "gate_call", "body", "gate_return", "end"]
        if sw
        else [
            "start",
            "cfg",
            "proreg_g",
            "gate_call",
            "body",
            "gate_return",
            "leave",
            "end",
        ]
    )
    seqs = [int(markers[k]["sn"]) for k in ordered]
    require(seqs == sorted(set(seqs)), "Execution order mismatch")
    if not sw:
        require(
            int(markers["cfg"]["pc"], 0) + 4 == symbols["proreg_g"],
            "Wrong config marker",
        )
    gate_begin = int(markers["start"]["tick"])
    gate_ret = int(markers["end"]["tick"])
    body = int(markers["body"]["tick"])
    return_gate = int(markers["gate_return"]["tick"])
    require(
        last >= gate_ret
        and all(
            (p - gate_begin) % 500 == 0
            for p in [gate_ret, last, body, return_gate]
        ),
        "Retired-boundary mismatch",
    )
    saves = {}
    owners = set()
    versions = {}
    loads = 0
    for e in events:
        k = e["kind"]
        sn = int(e["sn"])
        tick = int(e["tick"])
        pc = int(e["pc"], 0)
        if k == "marker":
            continue
        require(
            e["bank"] == "G" and not sw,
            "Unexpected floating or software gate loan",
        )
        ea = int(e["ea"], 0)
        arch = int(e["arch"])
        if k == "SAVE":
            require(
                body <= tick <= return_gate
                and info["b_lo"] <= pc < info["b_hi"],
                "SAVE outside original function",
            )
            require(
                ea == info["frame"] + 8 * (arch - 1)
                and ea not in versions
                and sn not in saves,
                "Invalid or repeated context version",
            )
            versions[ea] = sn
            saves[sn] = e
        elif k == "LOAD":
            require(
                int(markers["leave"]["tick"]) <= tick <= last
                and ea in versions
                and ea == info["frame"] + 8 * (arch - 1),
                "LOAD lacks preceding matching context value in this single complete call",
            )
            versions.pop(ea)
            loads += 1
        elif k == "borrower":
            require(
                any(
                    int(s["owner"]) == sn
                    and int(s["pc"], 0) == pc
                    and s["bank"] == e["bank"]
                    and int(s["tick"]) <= tick
                    for s in saves.values()
                ),
                "Owner lacks retired SAVE",
            )
            require(
                sn not in owners and info["b_lo"] <= pc < info["b_hi"],
                "Duplicate or wrong-body borrower",
            )
            owners.add(sn)
        else:
            raise ValueError(k)
    require(limit < 0 or len(saves) <= limit, "budget exceeded")
    require(
        mode not in ("sw", "k0") or not (saves or loads or owners),
        "borrow while disabled",
    )
    budgetfile = case / "budget-events.csv"
    budget = rows(budgetfile) if budgetfile.exists() else []
    charges = {int(r["save_sn"]): r for r in budget if r["event"] == "charge"}
    require(
        set(charges) == set(saves),
        f"Budget charges do not exactly match retired SAVE: {list(charges)} vs {list(saves)}",
    )
    if not sw:
        gen = int(markers["proreg_g"]["sn"])
        require(
            all(
                int(r["generation"]) == gen and int(r["limit"]) == limit
                for r in budget
            ),
            "Budget generation/limit differs",
        )
    blocked = [r for r in budget if r["event"] == "blocked"]
    require(
        all(int(r["charged"]) == limit for r in blocked),
        "Spurious limit refusal",
    )
    if limit >= 0:
        require(
            not saves or highest_charged(charges) == len(saves),
            "Inconsistent charged count",
        )
    q = dict(
        workload="mainSort",
        input=" ".join(DATA[dataset][:2]),
        mode=mode,
        budget=limit,
        complete_calls=1,
        gate_cycles=(gate_ret - gate_begin) // 500,
        body_cycles=(return_gate - body) // 500,
        post_return_cycles=(last - gate_ret) // 500,
        gate_to_exit_cycles=(last - gate_begin) // 500,
        start_tick=gate_begin,
        end_tick=gate_ret,
        exit_tick=last,
        save_retired=len(saves),
        retired_borrowers=len(owners),
        load_retired=loads,
        unresolved_at_exit=len(versions),
        first_budget_blocks=len(blocked),
        qemu_verified=True,
    )
    require(
        {int(s["owner"]) for s in saves.values()} == owners,
        "SAVE without a retired borrower",
    )
    save(case / "validated.json", q)
    return q


def highest_charged(charges):
    return max((int(v["charged"]) for v in charges.values()), default=0)
