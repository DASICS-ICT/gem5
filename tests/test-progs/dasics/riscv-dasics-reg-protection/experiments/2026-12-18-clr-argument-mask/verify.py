# SPDX-License-Identifier: BSD-3-Clause
"""Recompute CLR.A comparisons from the archived counters, without gem5."""

import csv
from collections import (
    Counter,
    defaultdict,
)
from math import isclose
from pathlib import Path
from statistics import (
    mean,
    median,
)

from regression import check

DATA = Path(__file__).resolve().parent / "data"
MODES = check.MODES
POLICIES = ("off", "x0", "x1", "auto")


def rows(name, count):
    with (DATA / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        data = list(csv.DictReader(stream))
    assert len(data) == count, (name, len(data))
    assert all(None not in r and None not in r.values() for r in data)
    return data


def grouped(name, count, *keys):
    groups = defaultdict(dict)
    for row in rows(name, count):
        key = tuple(row[k] for k in keys)
        assert row["mode"] not in groups[key], (name, key)
        groups[key][row["mode"]] = row
    for key, group in groups.items():
        assert set(group) == MODES, (name, key)
    return groups


def pct(base, new):
    return 100 * (base - new) / base


def equal(text, value):
    assert isclose(float(text), value, abs_tol=1e-10), (text, value)


def saving(mode, parameters):
    if mode == "sw":
        return 0
    return 80 if mode.startswith("i_") else 101 - parameters


def check_micro():
    for name, count in (("controlled-checks", 306), ("controlled", 612)):
        groups = grouped(name, count, "case", "workload", "calls")
        for (_, _, calls), group in groups.items():
            n = int(calls)
            sw = group["sw"]
            for mode, r in group.items():
                k = int(r["keep_g"]).bit_count() + int(r["keep_f"]).bit_count()
                assert r["status"] == "PASS" and int(r["parameters"]) == k
                assert int(r["cfg_retired"]) == n * (mode != "sw")
                assert int(r["ticks"]) == int(r["cycles"]) * 500
                assert int(sw["instructions"]) - int(
                    r["instructions"]
                ) == n * saving(mode, k)
                assert int(sw["cycles"]) - int(r["cycles"]) == int(r["saved"])
    for (case,), group in grouped("pressure", 198, "case").items():
        for mode, row in group.items():
            assert row["exit"] == "0"
            assert int(row["end_tick"]) - int(row["start_tick"]) == 500 * int(
                row["cycles"]
            )
            assert int(row["sw_cycles"]) == int(group["sw"]["cycles"])
            assert int(row["saved"]) == int(row["sw_cycles"]) - int(
                row["cycles"]
            )
            if mode.startswith("a_"):
                old = group["i_" + mode[2:]]
                assert int(row["saved_vs_i"]) == int(old["cycles"]) - int(
                    row["cycles"]
                ), case
    print("PASS 306 checks, 612 timings, 198 pressure records")


def check_libraries():
    keys = ("suite", "workload")
    functional = grouped("library-functional", 189, *keys)
    short = grouped("library-short", 189, *keys)
    runs = grouped("library-measurements", 378, *keys, "calls")
    assert set(short) == set(functional)
    assert set(runs) == {(*k, n) for k in short for n in ("1024", "4096")}
    for key, group in runs.items():
        n = int(key[-1])
        sw = group["sw"]
        for m, r in group.items():
            f, s = functional[key[:2]][m], short[key[:2]][m]
            assert f["status"] == "PASS"
            assert int(f["cfg_retired"]) == int(f["calls"]) * (m != "sw")
            for field in ("keep_g", "keep_f"):
                assert f[field] == s[field] == r[field]
            k = sum(int(r[x]).bit_count() for x in ("keep_g", "keep_f"))
            assert int(r["instructions"]) + n * saving(m, k) == int(
                sw["instructions"]
            )
            for field in ("loads", "stores"):
                assert int(sw[field]) - int(r[field]) == n * 24 * (m != "sw")
            for sample in (r, s):
                assert int(sample["warmup"]) == 128
                assert int(sample["cfg_retired"]) == (
                    128 + int(sample["calls"])
                ) * (m != "sw")
                assert int(sample["cycles"]) * 500 == int(sample["ticks"])
                assert sample["save"] == sample["load"] == "0"
    seen = set()
    for row in rows("libraries", 168):
        key = tuple(row[x] for x in (*keys, "calls"))
        p = row["policy"]
        assert p in POLICIES and (key, p) not in seen
        seen.add((key, p))
        group = runs[key]
        sw, old, new = (
            int(group[m]["cycles"]) for m in ("sw", "i_" + p, "a_" + p)
        )
        assert (sw, old, new) == tuple(
            int(row[k + "_cycles"]) for k in ("sw", "i", "a")
        )
        for base, ref in (("sw", sw), ("i", old)):
            equal(row["pct_" + base], pct(ref, new))
            equal(row["gain_" + base], (ref - new) / int(row["calls"]))
    print("PASS 21 library inputs and 168 time comparisons")


def check_steps(apps):
    sites = rows("app-sites", 279)
    for (name,), group in apps.items():
        for mode, r in group.items():
            samples = [
                x for x in sites if x["mode"] == mode and x["workload"] == name
            ]
            assert all(
                sum(int(x[k]) for k in ("faster", "equal", "slower"))
                == int(x["calls"])
                for x in samples
            )
            protected = [x for x in samples if x["protected"] == "1"]
            assert sum(int(x["calls"]) for x in protected) == int(r["calls"])
            assert sum(int(x["cycles"]) for x in protected) == int(
                r["window_cycles"]
            )
            assert sum(int(x["cycles"]) for x in samples) == int(
                r["cycles"]
            ) - int(r["other_cycles"])
    steps = grouped("steps", 225, "step")
    for mode, r in apps[("full",)].items():
        end = window = calls = 0
        for number in range(1, 26):
            modes = steps[(str(number),)]
            s = modes[mode]
            assert (
                end
                == int(s["start"])
                <= int(s["first"])
                < int(s["last"])
                <= int(s["end"])
            )
            end = int(s["end"])
            assert (
                int(s["cycles"])
                == end - int(s["start"])
                == int(s["window"]) + int(s["outside"])
            )
            assert int(s["calls"]) == 139392
            window += int(s["window"])
            calls += int(s["calls"])
            equal(
                s["pct_sw"], pct(int(modes["sw"]["cycles"]), int(s["cycles"]))
            )
            if mode.startswith("a_"):
                ref = modes["i_" + mode[2:]]
                equal(s["pct_i"], pct(int(ref["cycles"]), int(s["cycles"])))
                equal(
                    s["i_gain_per_call"],
                    (int(ref["window"]) - int(s["window"])) / 139392,
                )
        assert end == int(r["cycles"]) and window == int(r["window_cycles"])
        assert calls == int(r["calls"]) == 3484800
    print("PASS BWaves, 225 intervals covering 31,363,200 calls")


def check_joint():
    joint = grouped("joint", 9)[()]
    blocks = grouped("joint-blocks", 63, "macroblock")
    funcs = grouped("joint-functions", 18, "function")
    calls = rows("joint-calls", 2646)
    for m, row in joint.items():
        segment = [r for r in calls if r["mode"] == m]
        assert Counter(x["function"] for x in segment) == {
            "setup": 14,
            "chroma": 280,
        }
        for (name,), group in funcs.items():
            selected = [x for x in segment if x["function"] == name]
            assert len(selected) == int(group[m]["calls"])
            assert sum(int(x["cycles"]) for x in selected) == int(
                group[m]["gate_cycles"]
            )
        end = int(row["start_tick"])
        for block in range(7):
            b = blocks[(str(block),)][m]
            assert int(b["start_tick"]) == end
            end = int(b["end_tick"])
            assert end - int(b["start_tick"]) == int(b["cycles"]) * 500
            selected = [x for x in segment if int(x["macroblock"]) == block]
            assert sum(int(x["cycles"]) for x in selected) == int(
                b["gate_cycles"]
            )
        assert (
            end
            == int(row["end_tick"])
            == int(row["start_tick"]) + int(row["cycles"]) * 500
        )
    print("PASS H.264, 63 macroblocks and 2,646 calls")
    return joint


def check_spec(pairs):
    seen = set()
    for s in rows("spec-sensitivity", 120):
        p, base, omit = s["policy"], s["ref"], s["excluded"]
        key = (p, base, omit)
        assert p in POLICIES and base in ("i", "sw") and key not in seen
        seen.add(key)
        cohort = [
            g["a_" + p]
            for (suite, name), g in pairs.items()
            if suite == "spec" and name != omit
        ]
        assert len(cohort) == int(s["n"]) == (14 if omit == "none" else 13)
        ref = [int(x[base]) for x in cohort]
        actual = [int(x["cycles"]) for x in cohort]
        gains = [pct(a, b) for a, b in zip(ref, actual)]
        for label, n in (("win", 1), ("tie", 0), ("loss", -1)):
            assert int(s[label]) == sum((x > 0) - (x < 0) == n for x in gains)
        for kind, metric in (
            ("mean", mean),
            ("median", median),
            ("min", min),
            ("max", max),
        ):
            equal(s[kind + "_pct"], metric(gains))
        assert sum(ref) - sum(actual) == int(s["sum_saved"])
        equal(s["pooled_pct"], pct(sum(ref), sum(actual)))
    print("PASS 120 SPEC sensitivity rows")


def verify():
    if not __debug__:
        raise RuntimeError("Run without Python optimization")
    check_micro()
    check_libraries()
    apps = grouped("app-summary", 63, "workload")
    check_steps(apps)
    joint = check_joint()
    spec = grouped("spec", 126, "workload")
    huff = grouped("huffman", 18, "workload")
    pairs = grouped("paired", 216, "suite", "workload")
    original = {
        **{("spec", k): v for (k,), v in spec.items()},
        **{("huff", k): v for (k,), v in huff.items()},
        ("encoder", "H264"): joint,
    }
    for (w,), v in apps.items():
        suite = "frequency" if w in ("one", "two", "all") else "process"
        original[suite, w] = v
    assert pairs.keys() == original.keys()
    for key, variants in pairs.items():
        suite, name = key
        for mode, r in variants.items():
            obs = original[key][mode]
            calls = int(r["calls"])
            assert calls == int(obs["calls"])
            assert int(obs["cfg_retired"]) == calls * (mode != "sw")
            cycles, win = int(r["cycles"]), int(r["window"])
            assert cycles == int(
                obs["full_cycles" if suite in ("spec", "huff") else "cycles"]
            )
            assert win == int(
                obs["gate_cycles" if suite == "encoder" else "window_cycles"]
            )
            if suite == "encoder":
                gain = (
                    80 * calls + 3906 * mode.startswith("a_")
                    if mode != "sw"
                    else 0
                )
                insts = "roi_insts"
            else:
                assert int(r["process_cycles"]) * 500 == int(obs["sim_ticks"])
                n = (
                    sum(int(obs["keep_" + x]).bit_count() for x in "gf")
                    if suite in ("huff", "spec")
                    else 2
                )
                gain = calls * saving(mode, n)
                insts = "sim_insts"
            assert int(r["insts"]) == int(obs[insts])
            diff = int(original[key]["sw"][insts]) - int(obs[insts])
            assert (
                diff
                == int(r["actual_insts_saved"])
                == int(r["expected_gate_saving"])
                == gain
            )
            references = [("sw", "sw", "pct_sw", "saved")]
            if mode.startswith("a_"):
                references.append(("i_" + mode[2:], "i", "pct_i", "i_saved"))
            for ref, col, rate, delta in references:
                base = int(variants[ref]["cycles"])
                assert int(r[col]) == base
                equal(r[rate], pct(base, cycles))
                assert int(r[delta]) == base - cycles
                prefix = "i_" if col == "i" else ""
                inside = int(variants[ref]["window"]) - win
                assert inside == int(r[prefix + "window_saved"])
                assert inside + int(r[prefix + "outside_saved"]) == int(
                    r[delta]
                )
    check_spec(pairs)
    check.verify()
    print("PASS 216 measured runs and all matched cycle deltas")


if __name__ == "__main__":
    verify()
