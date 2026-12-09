# SPDX-License-Identifier: BSD-3-Clause

"""Validate per-call loan identity for single-call guest runs."""

import configparser
import csv
import json
import re
from collections import Counter
from pathlib import Path

MODES = {"sw": -1, "k0": 0, "k1": 1, "k2": 2, "k4": 4, "unlimited": -1}


def fail(x, s):
    if not x:
        raise ValueError(s)


def rows(p):
    with Path(p).open() as f:
        return list(csv.DictReader(f))


def number(v):
    return int(v, 0) if isinstance(v, str) else int(v)


def inspect(case, mode, symbols, body_lo, body_hi):
    case = Path(case)
    if not isinstance(symbols, dict):
        symbols = json.loads(Path(symbols).read_text())
    expected = {k: number(v) for k, v in symbols["markers"].items()}
    frame = number(symbols["frame"])
    bound = MODES[mode]
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(case / "m5out/config.ini")
    cpu = cfg["system.cpu"]
    fail(
        cpu["type"] == "BaseO3CPU"
        and [
            cpu.getint(k)
            for k in (
                "numROBEntries",
                "numPhysIntRegs",
                "numPhysFloatRegs",
                "numThreads",
                "dasicsNumBorrowCandidates",
                "dasicsIntLoanBudget",
            )
        ]
        == [96, 128, 160, 1, 31, bound]
        and cpu.getboolean("dasicsSaveProbe") == (mode != "sw"),
        f"{case}: configuration mismatch",
    )
    period = cfg[cpu["clk_domain"]].getint("clock")
    fail(period == 500, "unexpected period")
    marks = {}
    saved = {}
    saved_slots = set()
    slots = {}
    consumed = set()
    loads = []
    last_tick = last_sn = -1
    for r in rows(case / "m5out/committed.csv"):
        t, sn, pc, owner, arch, phys, addr = map(
            number,
            [
                r[k]
                for k in ("tick", "sn", "pc", "owner", "arch", "phys", "ea")
            ],
        )
        k = r["kind"]
        bank = r["bank"]
        fail(t >= last_tick and sn >= last_sn, f"non-ordered commit {r}")
        last_tick, last_sn = t, sn
        if k == "marker":
            label = r["label"]
            fail(
                label in expected
                and pc == expected[label]
                and label not in marks,
                f"unexpected/repeated marker {r}",
            )
            marks[label] = (t, sn, pc)
            continue
        fail(mode != "sw" and bank == "G", f"{case}: unexpected {k}/{bank}")
        if k in ("SAVE", "LOAD"):
            fail(
                1 <= arch <= 31
                and addr == frame + 8 * (arch - 1)
                and phys >= 0,
                f"bad context slot {r}, frame={frame:#x}",
            )
        if k == "SAVE":
            fail(
                body_lo <= pc < body_hi
                and owner > sn
                and owner not in saved
                and addr not in saved_slots,
                f"bad single-call save {r}",
            )
            saved[owner] = (t, sn, pc, arch, phys, addr)
            saved_slots.add(addr)
            slots[addr] = owner
        elif k == "borrower":
            fail(
                sn in saved
                and sn not in consumed
                and saved[sn][2] == pc
                and saved[sn][4] == phys
                and t >= saved[sn][0],
                f"unmatched borrower: {r}",
            )
            consumed.add(sn)
        elif k == "LOAD":
            fail(
                addr in slots and sn < owner and saved[slots[addr]][3] == arch,
                f"load without matching saved version: {r}",
            )
            source = slots.pop(addr)
            loads.append((sn, source, addr, t))
        else:
            raise ValueError(f"unexpected {r}")
    for k in ("start", "end", "body", "gate_call", "gate_return", "gate_ret"):
        fail(k in marks, f"missing mark {case} {k}")
    fail(
        marks["start"][0]
        <= marks["gate_call"][0]
        <= marks["body"][0]
        <= marks["gate_return"][0]
        <= marks["gate_ret"][0]
        <= marks["end"][0],
        ("gate order", case, marks),
    )
    if mode != "sw":
        for k in ("cfg", "proreg_g", "leave"):
            fail(k in marks, f"{case}: missing {k}")
        fail(
            marks["start"][1]
            <= marks["cfg"][1]
            < marks["proreg_g"][1]
            < marks["gate_call"][1]
            and marks["gate_return"][1]
            <= marks["leave"][1]
            < marks["gate_ret"][1],
            ("cfg/leave order", case),
        )
        for t, sn, *_ in saved.values():
            fail(
                marks["body"][1] <= sn < marks["gate_return"][1],
                f"{case}: save outside protected body",
            )
        for sn, *_ in loads:
            fail(
                sn > marks["leave"][1], f"{case}: unexpected load before LEAVE"
            )
    fail(consumed == set(saved), f"{case}: SAVE without retired borrower")
    if bound >= 0:
        fail(len(saved) <= bound, f"{case}: budget exceeded")
    exitmatches = re.findall(
        r"^Exiting @ tick (\d+) because exiting with last active thread context\. Guest exit code: 0$",
        (case / "gem5.log").read_text(),
        re.M,
    )
    fail(len(exitmatches) == 1, f"{case}: failed guest")
    ex = int(exitmatches[0])
    start = marks["start"][0]
    end = marks["end"][0]
    fail(
        ex >= end
        and (ex - start) % period == 0
        and (end - start) % period == 0,
        f"{case}: boundary",
    )
    charged = {}
    budget = case / "budget-events.csv"
    events = rows(budget) if budget.exists() else []
    for r in events:
        if r["event"] != "charge":
            continue
        fail(
            int(r["limit"]) == bound
            and int(r["generation"]) == marks["proreg_g"][1],
            f"{case}: generation/limit",
        )
        original = int(r["owner_sn"])
        v = saved.get(original)
        fail(
            v is not None
            and original not in charged
            and int(r["save_sn"]) == v[1]
            and number(r["pc"]) == v[2]
            and int(r["arch"]) == v[3]
            and int(r["phys"]) == v[4]
            and number(r["slot"]) == v[5],
            f"{case}: charge identity",
        )
        charged[original] = int(r["charged"])
        fail(
            int(r["charged"]) == len(charged),
            f"{case}: wrong cumulative charge",
        )
    fail(
        charged.keys() == saved.keys(),
        f"{case}: mismatched committed quota events",
    )
    return dict(
        mode=mode,
        status="PASS",
        calls=1,
        window_cycles=(end - start) // period,
        gate_to_exit_cycles=(ex - start) // period,
        gate_start_tick=start,
        gate_end_tick=end,
        exit_tick=ex,
        retired_save=len(saved),
        retired_borrower=len(consumed),
        retired_load=len(loads),
        outstanding_slots_without_load=len(slots),
        unmatched_retired_save=len(saved) - len(consumed),
        blocked=any(r["event"] == "blocked" for r in events),
        budget_charges=len(charged),
        saved_phys=[list(v) for v in saved.values()],
        load_to_save_owner=[list(v) for v in loads],
    )
