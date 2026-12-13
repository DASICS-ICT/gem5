# SPDX-License-Identifier: BSD-3-Clause
"""Check the archived measurements without a simulator or SPEC inputs."""

import csv
import json
import runpy
from collections import Counter
from itertools import combinations
from math import isclose
from pathlib import Path
from statistics import (
    mean,
    median,
)

ROOT = Path(__file__).resolve().parent
MODES = ("sw", "off", "retire", "s0", "all")


def read(name):
    with (ROOT / f"{name}.csv").open(newline="") as stream:
        return list(csv.DictReader(stream))


def index(name, *keys):
    rows = read(name)
    table = {tuple(r[k] for k in keys): r for r in rows}
    assert len(rows) == len(table), name
    return table


def check_runs():
    data = index("five/measurements", "workload", "version")
    status = index("five/status", "workload", "version")
    overview = index("five/overview", "workload")
    pairs = index("five/comparisons", "workload", "baseline", "variant")
    calls = index("five/calls", "workload", "call")
    protocol = json.loads((ROOT / "replay/protocol.json").read_text())
    assert len(data) == 40 and len(overview) == len(protocol) == 8
    assert status.keys() == data.keys() and len(pairs) == 80
    assert all(r["exit_code"] == "0" for r in status.values())
    assert sum(int(r["references"]) for r in data.values()) == 110
    assert len(calls) == sum(int(r["calls"]) for r in overview.values()) == 521
    for (work,), row in overview.items():
        n = int(row["calls"])
        group = [calls[work, str(j)] for j in range(1, n + 1)]
        for m in MODES:
            r = data[work, m]
            spec = protocol[work][m if m in MODES[:2] else "immediate"]
            assert n == int(r["calls"]) == spec["calls"]
            assert len(spec["output_references"]) == int(r["references"])
            assert r["fpr"] == "0" and r["saves"] == r["borrowers"]
            if m in MODES[:2]:
                assert r["saves"] == r["loads"] == "0"
            assert r["roi"] == row[m]
            for j, call in enumerate(group):
                start = int(call[m + "_start"])
                stop = int(call[m + "_stop"])
                end = start + int(call[m + "_period"])
                if j + 1 < n:
                    assert end == int(group[j + 1][m + "_start"])
                assert start <= stop <= end
                assert stop - start == int(call[m + "_gate"])
                assert end - stop == int(call[m + "_outside"])
            for field in ("gate", "outside", "period"):
                total = sum(int(c[m + "_" + field]) for c in group)
                assert total == int(r["roi" if field == "period" else field])
        for base, variant in combinations(MODES, 2):
            pair = pairs[work, base, variant]
            for field in ("roi", "gate", "outside"):
                original = int(data[work, base][field])
                saved = original - int(data[work, variant][field])
                assert saved == int(pair[field + "_saved"])
                pct = 100 * saved / original
                assert isclose(pct, float(pair[field + "_saved_pct"]))
                if variant == "all" and field == "roi":
                    assert int(row["saved_vs_" + base]) == saved
                    assert isclose(float(row["pct_vs_" + base]), pct)
    for base in MODES[:-1]:
        delta = [int(r[base]) - int(r["all"]) for r in overview.values()]
        wins = sum(x > 0 for x in delta)
        print(
            f"all vs {base}: {wins} wins, {delta.count(0)} ties, "
            f"{sum(x < 0 for x in delta)} losses"
        )
    print("40 runs, 521 calls per mode, 80 pairwise comparisons")
    return data, {k: v for (w, k), v in calls.items() if w == "chroma"}


def check_backups(data):
    summary = index("five/backup_summary", "workload", "mode")
    assert len(summary) == 24
    total = 0
    for mode in MODES[2:]:
        events = index(f"five/backup_events-{mode}", "workload", "save_sn")
        total += len(events)
        assert all(e["mode"] == mode for e in events.values())
        for (work, m), row in summary.items():
            if m != mode:
                continue
            seq = [e for (w, _), e in events.items() if w == work]
            retired = [e for e in seq if e["retired"] == "1"]
            canceled = [e for e in seq if e["cancel_tick"]]
            assert len(retired) + len(canceled) == len(seq)
            assert len(retired) == int(row["retired"])
            assert len(canceled) == int(row["canceled"])
            assert data[work, m]["saves"] == row["retired"]
            assert data[work, m]["loads"] == row["retired_loads"]
            for e in retired:
                assert not e["cancel_tick"]
                assert int(e["capture_tick"]) <= int(e["permit_tick"])
                if m == "all":
                    assert e["handoff_tick"] == e["capture_tick"]
            early = sum(
                int(e["permit_tick"]) < int(e["retire_tick"]) for e in retired
            )
            assert early == int(row["retired_permitted_before_retire"])
            moved = [e for e in canceled if e["handoff_tick"]]
            assert len(moved) == int(row["canceled_after_handoff"])
            for field, key in (
                ("retain_tick", "retained_after_handoff"),
                ("ack_tick", "retained_ack"),
            ):
                assert sum(bool(e[field]) for e in moved) == int(row[key])
    assert total == 8787
    print(
        f"{total} SAVE attempts checked against retirement and cancel counts"
    )


def check_chroma(windows):
    targets = index("chroma/paired228", "call")
    history = {
        r["call"]: r
        for r in read("profile/chroma_add")
        if r["capture_saved_arch"] == "18"
    }
    assert len(windows) == 256 and len(targets) == len(history) == 228
    assert {c for (c,) in targets} == set(history)
    marks = {}
    for m in MODES:
        table = index(f"chroma/instructions-{m}", "call", "offset")
        assert len(table) == 228 * 14
        assert all(r["mode"] == m for r in table.values())
        if marks:
            assert table.keys() == marks["sw"].keys()
            for key, row in table.items():
                assert row["pc"] == marks["sw"][key]["pc"]
                assert row["op"] == marks["sw"][key]["op"]
        marks[m] = table
    delay = Counter()
    for (call,), row in targets.items():
        for m, table in marks.items():
            x = table[call, "193"]
            assert x["pc"] == "0xb754e" and x["op"] == "c_add"
            assert x["save_arch"] == ("ordinary" if m in MODES[:2] else "G18")
            assert table[call, "192"]["dst"] in x["src"].split()
            assert x["dst"] in table[call, "194"]["src"].split()
            for field in ("issue", "wb", "retire", "gate"):
                assert row[m + "_" + field] == x[field]
            assert x["gate"] == windows[call][m + "_gate"]
            if m != "sw":
                assert x["ordinal"] == history[call]["ordinal"]
                assert x["digest"] == marks["s0"][call, "193"]["digest"]
            if m in ("retire", "s0"):
                assert int(x["issue"]) == int(x["save_retire"]) + 1
                assert x["issue"] == x["permit"]
            if m == "all":
                assert x["capture"] == x["permit"]
                assert x["ready_at_permit"] == "0"
                assert x["issue"] == table[call, "192"]["wb"]
                assert int(x["issue"]) < int(x["wb"]) < int(x["save_retire"])
                delay[int(x["issue"]) - int(x["permit"])] += 1
            else:
                for k in (
                    "issue",
                    "wb",
                    "retire",
                    "gate",
                    "outside",
                    "period",
                ):
                    saving = int(x[k]) - int(marks["all"][call, "193"][k])
                    assert saving == int(row[k + "_saved_vs_" + m])
    assert delay == {27: 222, 26: 6}
    for k in ("issue", "wb", "retire", "gate"):
        values = [int(r[k + "_saved_vs_s0"]) for r in targets.values()]
        assert min(values) > 0
        print(
            f"228 {k} leads vs s0: mean {mean(values):.3f}, "
            f"median {median(values)}, sum {sum(values)}"
        )
    for field, expected in (
        ("gate", 39318),
        ("outside", 2898),
        ("period", 42216),
    ):
        assert (
            sum(
                int(r["s0_" + field]) - int(r["all_" + field])
                for r in windows.values()
            )
            == expected
        )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions")
    for folder in ("chain", "functional", "profile"):
        runpy.run_path(str(ROOT / folder / "verify.py"), run_name="__main__")
    measurements, chroma = check_runs()
    check_backups(measurements)
    check_chroma(chroma)
    print("All archive checks passed.")
