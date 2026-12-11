# SPDX-License-Identifier: BSD-3-Clause
"""Recompute key comparisons from the archived tables without running gem5."""

import csv
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def table(name, count):
    with (ROOT / name).open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == count, (name, len(rows), count)
    return rows


def by(rows, *fields):
    indexed = {tuple(r[k] for k in fields): r for r in rows}
    assert len(indexed) == len(rows), ("duplicate key", fields)
    return indexed


def check_sweeps():
    fixed = table("x/x-sweep.csv", 77)
    points = by(fixed, "workload", "policy")
    comparisons = table("compare/comparison.csv", 134)
    idx = by(comparisons, "group", "workload", "policy")
    assert Counter(r["group"] for r in comparisons) == {
        "delay": 77,
        "budget": 30,
        "adaptive": 27,
    }
    fixed_policies = [str(k) for k in range(9)]
    for s in table("x/x-summary.csv", 7):
        w = s["workload"]
        for p in ["sw", "off", *fixed_policies]:
            row, ref = points[w, p], idx["delay", w, p]
            for a, b in [
                ("new_roi", "cycles"),
                ("old_roi", "old_cycles"),
                ("new_gate_sum", "gate_cycles"),
                ("calls", "calls"),
                ("new_SAVE", "save"),
                ("new_LOAD", "load"),
            ]:
                assert row[a] == ref[b], (w, p, a)
            for side in ("old", "new"):
                sw, roi = (
                    int(points[w, "sw"][side + "_roi"]),
                    row[side + "_roi"],
                )
                assert sw - int(roi) == int(row[side + "_saved_vs_sw_roi"])
        for side in ("old", "new"):
            for metric, end in [("roi", "roi"), ("gate_sum", "gate")]:
                values = {
                    p: int(points[w, p][f"{side}_{metric}"])
                    for p in fixed_policies
                }
                best = min(values.values())
                ties = "|".join(
                    p for p, value in values.items() if value == best
                )
                assert int(s[f"{side}_best_{metric}"]) == best, (w, side, end)
                assert s[f"{side}_best_x_{end}"] == ties, (w, side, end)
    for winner in table("compare/winners.csv", 19):
        family = winner["group"], winner["workload"]
        rows = [
            r
            for (g, w, p), r in idx.items()
            if (g, w) == family and p not in ("sw", "off")
        ]
        for side, metric in [("new", "cycles"), ("old", "old_cycles")]:
            best = min(int(r[metric]) for r in rows)
            ties = {r["policy"] for r in rows if int(r[metric]) == best}
            assert int(winner[f"winning_{side}_cycles"]) == best, family
            assert set(winner[f"winning_{side}"].split("|")) == ties, family
    for r in table("compare/pinned-controls.csv", 7):
        ref = idx[r["group"], r["workload"], r["policy"]]
        assert r["roi"] == r["old_roi"] == ref["old_cycles"]
        assert r["matches_archive"] == "True"
    for r in table("compare/budget-accounting.csv", 30):
        assert int(r["reserve"]) - int(r["cancel"]) == int(r["charged"])
        assert (
            r["peak_pending"]
            == idx["budget", r["workload"], r["policy"]]["peak_inflight"]
        )


def check_production():
    pairs = table("real/paired-cycles.csv", 29)
    totals = by(
        table("real/process-wide-counters.csv", 58),
        "workload",
        "mode",
        "version",
    )
    changed = []
    for row in pairs:
        delta = int(row["old_full"]) - int(row["new_full"])
        assert delta == int(row["new_saved_vs_old"])
        for side in ("old", "new"):
            roi = int(row[side + "_full"])
            assert roi == int(row[side + "_gate"]) + int(
                row[side + "_outside"]
            )
            full = totals[row["workload"], row["mode"], side]
            assert roi <= int(full["system.cpu.numCycles"])
        if row["mode"] in ("sw", "off"):
            assert delta == 0
        else:
            changed.append((delta > 0) - (delta < 0))
    assert Counter(changed) == {1: 4, -1: 6, 0: 1}
    pressure = by(
        table("pressure/pressure-summary.csv", 24), "case", "model", "policy"
    )
    for d in table("pressure/pressure-deltas.csv", 36):
        case, model, policy, base = (
            d[k] for k in ("case", "model", "policy", "baseline")
        )
        b = (
            pressure[case, "old", policy]
            if base == "old-model"
            else (pressure[case, model, base])
        )
        for key in (
            "b_ret",
            "return_gate",
            "caller",
            "after_b",
            "whole_cycles",
        ):
            assert int(d[key]) == int(b[key]) - int(
                pressure[case, model, policy][key]
            )
    zero = by(
        table("pressure/zero-summary.csv", 68), "case", "model", "policy"
    )
    for d in table("pressure/zero-deltas.csv", 17):
        control = zero[d["case"], "new", "on"]
        assert all(
            int(v) == 0
            for k, v in d.items()
            if k.startswith("different_windows")
            or k.endswith(("old_minus_new", "off_minus_on"))
        )
        for model, policy in (("old", "on"), ("new", "on"), ("new", "off")):
            r = zero[d["case"], model, policy]
            assert int(r["injected_save"]) == 0
            for k in (
                "roi_cycles",
                "ret_to_gate",
                "gate_ret",
                "call_to_caller",
                "whole_cycles",
            ):
                assert r[k] == control[k]
    old, new = table("functional/matched-rename.csv", 2)
    assert all(
        old[k] == new[k]
        for k in ("retired_guest_ordinal", "pc", "sn", "first_shortage_cycle")
    )
    assert int(old["rename_cycle"]) - int(new["rename_cycle"]) == 97
    assert int(new["retire_cycle"]) - int(old["retire_cycle"]) == 4


def check_admission():
    cases = by(table("cap/summary.csv", 19), "guest", "setting")
    for (guest, setting), r in cases.items():
        assert (
            r["result"] == "PASS"
            and r["committed_saves"] == r["committed_loads"]
        )
        for bank in ("g", "f"):
            cap = int(r["limit_" + bank])
            assert not cap or int(r["pending_" + bank]) <= cap
        if setting == "default":
            explicit = cases[guest, "g0-f0"]
            assert all(r[k] == explicit[k] for k in r if k != "setting")
            assert int(r["matching_prior_events"]) > 0
    witness = json.loads((ROOT / "cap/fault-reuse.json").read_text())
    a, b = (
        witness[k]
        for k in ("cancelled_owner_reservation", "subsequent_reservation")
    )
    assert a["end_order"] < witness["trap_entry_order"] < b["start"]
    reservations = by(table("cap/reservations.csv", 5), "save")
    for event in (a, b):
        record = reservations[str(event["save"]),]
        assert record["bank"] == "FPR" and event["end"] == record["cleanup"]
        assert int(record["committed_load"]) == event["load"]
    blocked = table("cap/blocked.csv", 103)
    rejected = sum(
        str(a["save"]) in r["pending_saves"].split("|")
        for r in blocked
        if r["bank"] == "FPR"
    )
    assert rejected == witness["fault_reservation_cap_rejections"]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to enable the evidence checks.")
    check_sweeps()
    check_production()
    check_admission()
    print("PASS: 77 fixed-delay rows, 134 comparisons, 7 pinned controls,")
    print("29 production pairs, 24 pressure runs, 17 zero-loan workloads,")
    print("one matched Rename instruction and 19 bank-limit cases.")
