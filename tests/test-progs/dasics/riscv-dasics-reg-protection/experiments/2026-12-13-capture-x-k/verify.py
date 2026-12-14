# SPDX-License-Identifier: BSD-3-Clause
"""Audit the archived experiment using only Python's standard library."""

import csv
import json
import runpy
from collections import Counter
from itertools import combinations
from math import isclose
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PRIOR = ROOT.parent / "2026-12-13-scalar-capture"
FULL = (
    "OFF",
    "R02",
    "R03",
    "R0U",
    "R12",
    "R13",
    "R1U",
    "C02",
    "C03",
    "C0U",
    "C12",
    "C13",
    "C1U",
)
PILOT = ("OFF", "R0U", "C0U")


def rows(path, delimiter=","):
    with (ROOT / path).open(newline="") as stream:
        return list(csv.DictReader(stream, delimiter=delimiter))


def index(data, *keys):
    lookup = {tuple(r[k] for k in keys): r for r in data}
    assert len(lookup) == len(data), keys
    return lookup


def checks():
    tasks = rows("checks/status.tsv", "\t")
    assert len(index(tasks, "case")) == 97
    assert all(r["exit_code"] == "0" for r in tasks)
    registers = rows("checks/registers.csv")
    assert len(registers) == 63 and registers == rows(
        PRIOR / "functional/registers.csv"
    )
    tests = index(rows("checks/directed.csv"), "mode", "case")
    waits = rows("checks/waits.csv")
    assert len(tests) == 104 and len(waits) == 12
    for m in "RC":
        assert any(r["mode"] == m + "1U" and int(r["ordinary"]) for r in waits)
        assert tests[m + "01", "retain-before-capture"]["G_refund"] == "1"
        for c in ("retain-squash", "retain-after-write"):
            assert (
                tests[m + "01", c]["G_keep"]
                == tests[m + "01", c]["G_charge"]
                == "1"
            )
        assert tests[m + "01", "owner-only"]["orphan"] == "1"
        for k in "0123":
            assert tests[m + "0" + k, "mix"]["G_charge"] == k
        assert int(tests[m + "03", "mix"]["F_charge"]) > 3
        assert tests[m + "0U", "mix"]["F_charge"] == "12"
        assert int(tests[m + "0U", "mix"]["F_wb_early"]) == (
            12 if m == "C" else 0
        )
    assert (ROOT / "checks/evidence.txt").read_text().count(
        "PASS TC squash"
    ) == 2
    print("PASS: 97 tasks, 63 timelines, 104 directed controls, 12 wait tests")


def grid(group, modes, size, calls, outputs):
    folder = ROOT / "results" / group
    data = index(rows(folder / "measurements.csv"), "workload", "version")
    times = index(rows(folder / "calls.csv"), "workload", "call")
    counters = index(
        rows(folder / "whole-run-counters.csv"), "workload", "version"
    )
    summary = rows(folder / "overview.csv")
    pairs = index(
        rows(folder / "comparisons.csv"), "workload", "baseline", "variant"
    )
    assert len(index(summary, "workload")) == size
    assert len(data) == size * len(modes) and data.keys() == counters.keys()
    assert len(times) == calls
    assert len(pairs) == size * len(list(combinations(modes, 2)))
    assert sum(int(r["references"]) for r in data.values()) == outputs
    for row in summary:
        w = row["workload"]
        sample = [times[w, str(n + 1)] for n in range(int(row["calls"]))]
        for v in modes:
            r = data[w, v]
            assert int(r["calls"]) == len(sample)
            assert r["roi"] == row[v] == counters[w, v]["roi"]
            assert r["gate"] == counters[w, v]["gate"]
            assert r["enabled"] == str(int(v != "OFF"))
            if v != "OFF":
                assert r["release"] == ("retire" if v[0] == "R" else "capture")
                assert r["x"] == v[1] and r["k"] == (
                    "unlimited" if v[2] == "U" else v[2]
                )
            for n, c in enumerate(sample):
                start, stop, gate, outside, period = (
                    int(c[v + "_" + k])
                    for k in ("start", "stop", "gate", "outside", "period")
                )
                assert stop - start == gate and gate + outside == period
                if n + 1 < len(sample):
                    assert int(sample[n + 1][v + "_start"]) == start + period
            for col in ("gate", "outside", "period"):
                assert sum(int(c[v + "_" + col]) for c in sample) == int(
                    r["roi" if col == "period" else col]
                )
            assert int(r["F_reserve"]) == 0
            if v == "OFF" or modes == PILOT:
                assert int(r["reserve"]) == int(r["load"]) == 0
            for bank in ("G_", "F_"):

                def count(key):
                    return int(r[bank + key])

                assert count("reserve") == count("refund") + count("charge")
                assert count("charge") == count("retire") + count("keep")
                assert count("send") == count("complete") == count("charge")
                if v.startswith("R"):
                    assert count("issued_early") == count("wb_early") == 0
            if r["k"] in ("2", "3"):
                assert int(r["G_peak_budget"]) <= int(r["k"])
        best = min(int(row[v]) for v in modes)
        assert int(row["min_roi"]) == best
        assert set(row["best_roi"].split()) == {
            v for v in modes if int(row[v]) == best
        }
        if modes == PILOT:
            assert len({row[v] for v in modes}) == 1
        for base, variant in combinations(modes, 2):
            pair = pairs[w, base, variant]
            for col in ("roi", "gate", "outside"):
                original = int(data[w, base][col])
                delta = original - int(data[w, variant][col])
                assert delta == int(pair[col + "_saved"])
                if original:
                    assert isclose(
                        100 * delta / original, float(pair[col + "_saved_pct"])
                    )
    effects = rows(folder / "effects.csv")
    assert len(effects) == (336 if modes == FULL else 6)
    for e in effects:
        parts = e["formula"].split()
        for k in list(e)[6:]:
            total = int(data[e["workload"], parts[0]][k])
            for op, v in zip(parts[1::2], parts[2::2], strict=True):
                assert op in ("+", "-")
                total += (1 if op == "+" else -1) * int(
                    data[e["workload"], v][k]
                )
            assert total == int(e[k]), (e["workload"], e["formula"], k)
    print(
        f"PASS: {group}, {len(data)} runs, {calls} calls per mode, {len(pairs)} pairs"
    )
    return data, times


def chroma(data, times):
    folder = ROOT / "chroma/results"
    history = {
        r["call"]
        for r in rows(PRIOR / "profile/chroma_add.csv")
        if r["capture_saved_arch"] == "18"
    }
    targets = index(rows(folder / "targets.csv"), "mode", "call")
    assert len(history) == 228 and len(targets) == len(FULL) * 228
    windows = index(rows(folder / "windows.csv"), "mode", "call")
    assert len(windows) == 256 * len(FULL)
    grouped = index(rows(folder / "summary.csv"), "mode")
    for v in FULL:
        tot = data["chroma", v]
        assert grouped[v,]["period"] == tot["roi"]
        instructions = index(
            rows(folder / f"instructions-{v}.csv"), "call", "offset"
        )
        assert len(instructions) == 228 * 14
        for n in range(1, 257):
            k = str(n)
            sample = windows[v, k]
            assert (
                sample["guest_count"] == "1884"
                and sample["path_sha256"] == windows["OFF", k]["path_sha256"]
            )
            for col in ("gate", "outside", "period"):
                assert sample[col] == times["chroma", k][v + "_" + col]
        for i in history:
            r = targets[v, i]
            assert r == instructions[i, "193"]
            assert r["gate"] == windows[v, i]["gate"]
            assert r["pc"] == "0xb754e" and r["op"] == "c_add"
            if v in ("R03", "C03", "R0U", "C0U"):
                assert r["save_arch"] == "G18"
                assert (int(r["wb"]) < int(r["save_retire"])) == v.startswith(
                    "C"
                )
            else:
                assert r["save_arch"] == "ordinary"
    charges = rows(folder / "charges-C.csv") + rows(folder / "charges-R.csv")
    assert len(index(charges, "mode", "call", "rank")) == 7296
    for v in ("C03", "R03", "C13", "R13"):
        group = [r for r in charges if r["mode"] == v and r["rank"] == "3"]
        assert len(group) == 228 and all(r["reg"] == "x18" for r in group)
        assert sum(r["offset"] == "193" for r in group) == (
            228 if v[1] == "0" else 0
        )
    totals = {v: int(data["chroma", v]["roi"]) for v in FULL}
    for x, expected in (("0", 11544), ("1", -19736)):
        capture = totals["C" + x + "2"] - totals["C" + x + "3"]
        retire = totals["R" + x + "2"] - totals["R" + x + "3"]
        assert capture - retire == expected
    for field, total in (
        ("entry", 47),
        ("body", 12304),
        ("tail", 0),
        ("outside", 2813),
        ("period", 15164),
    ):
        assert (
            sum(
                int(windows["C13", str(i)][field])
                - int(windows["C12", str(i)][field])
                for i in range(1, 257)
            )
            == total
        )
    chart = json.loads((folder / "figure/provenance.json").read_text())
    assert chart["cycles_saved"] == {
        v: totals["OFF"] - t for v, t in totals.items()
    }
    print(
        "PASS: chroma, 2,964 paired targets, 7,296 charges and 3,328 call windows"
    )


def main():
    if not __debug__:
        raise RuntimeError("Run without -O to enable the checks")
    checks()
    data, times = grid("main-grid", FULL, 8, 521, 286)
    others, _ = grid("pilots-three", PILOT, 6, 531, 18)
    previous = index(rows(PRIOR / "five/calls.csv"), "workload", "call")
    for key, r in times.items():
        for v, old in (("C0U", "all"), ("OFF", "off")):
            for part in ("start", "stop", "gate", "outside", "period"):
                assert r[v + "_" + part] == previous[key][old + "_" + part]
    gains = Counter()
    for w in {w for w, _ in data}:
        for name in FULL[1:7]:
            delta = int(data[w, name]["roi"]) - int(
                data[w, "C" + name[1:]]["roi"]
            )
            gains[(delta > 0) - (delta < 0)] += 1
    assert gains == {1: 6, 0: 37, -1: 5}
    controls = rows("controls/summary.csv")
    assert (
        len(controls) == 9
        and sum(int(r["references"]) for r in controls) == 21
    )
    assert sum(int(r["calls"]) for r in controls) == 242136 * 3
    for r in controls:
        assert all(
            int(r[k]) == 0
            for k in (
                "roi_delta_vs_dec11",
                "reserved",
                "charged",
                "injected_save",
                "injected_load",
            )
        )
    exits = index(rows("checks/exits.csv"), "workload", "variant")
    assert len(exits) == 131 and all(
        r["exit_code"] == "0" for r in exits.values()
    )
    assert set(exits) == set(data) | set(others) | {
        (r["workload"], r["mode"]) for r in controls
    }
    margins = rows("pressure/margins.csv")
    assert len(index(margins, "workload", "set")) == 12
    assert all(
        min(int(r["f_free_min"]), int(r["g_free_min"])) > 0 for r in margins
    )
    assert len(rows("screen/summary.csv")) == 12
    chroma(data, times)
    print("PASS: 131 configurations and 325 recorded output comparisons")
    runpy.run_path(str(ROOT / "iqfu/verify.py"), run_name="__main__")


if __name__ == "__main__":
    main()
