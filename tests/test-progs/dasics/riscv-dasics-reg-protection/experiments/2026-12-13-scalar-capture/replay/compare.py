# SPDX-License-Identifier: BSD-3-Clause
"""Compare five fresh simulations of each standalone application input."""

import csv
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parents[2] / "experiments/2026-12-13-scalar-capture/profile"
MODES = ("sw", "off", "retire", "s0", "all")
WORK = (
    "program",
    "dryer",
    "byoudoin",
    "fallback",
    "dist",
    "dct",
    "setup",
    "chroma",
)
LABEL = dict(
    program="mainSort / input.program",
    dryer="mainSort / dryer.jpg",
    byoudoin="mainSort / byoudoin.jpg",
    fallback="fallbackSort / dryer.jpg",
    dist="find_distortion",
    dct="dct_luma_16x16",
    setup="SetupFastFullPelSearch",
    chroma="OneComponentChromaPrediction4x4",
)


def rows(path):
    with path.open() as src:
        yield from csv.DictReader(src)


def export(path, items):
    assert items
    keys = dict.fromkeys(k for row in items for k in row)
    with path.open("x", newline="") as stream:
        writer = csv.DictWriter(stream, keys, lineterminator="\n")
        writer.writeheader()
        writer.writerows(items)


def cycles(tick):
    x = int(tick)
    assert x % 500 == 0, x
    return x // 500


def measured(kind, version):
    d = HERE / version / kind
    assert (d / "exit-code").read_text().strip() == "0"
    v = json.loads((d / "verified.json").read_text())
    assert v["version"] == version and v["workload"] == kind
    win = list(rows(d / "windows.csv"))
    counts = Counter()
    for x in rows(d / "m5out/committed.csv"):
        if x["kind"] == "SAVE":
            counts[x["bank"], int(x["arch"])] += 1
    assert sum(counts.values()) == v["retired_save"]
    assert len(win) == v["calls"]
    loads = 0
    for x in rows(d / "m5out/path.csv"):
        if x["kind"] == "L":
            loads += 1
    assert loads == v["retired_load"]
    values = []
    for j, w in enumerate(win):
        assert int(w["call"]) == j + 1
        t = cycles(w["start_tick"])
        ret = cycles(w["end_tick"])
        next_start = cycles(
            win[j + 1]["start_tick"] if j + 1 < len(win) else v["exit_tick"]
        )
        assert ret - t == int(w["window_cycles"]) and t <= ret <= next_start
        values.append(
            dict(
                start=t,
                stop=ret,
                gate=ret - t,
                outside=next_start - ret,
                period=next_start - t,
            )
        )
    meta = dict(
        workload=kind,
        version=version,
        calls=v["calls"],
        roi=v["full_cycles"],
        gate=v["window_cycles"],
        outside=v["outside_windows_cycles"],
        saves=v["retired_save"],
        loads=v["retired_load"],
        borrowers=v["retired_borrower"],
        s0=counts["G", 8],
        s1=counts["G", 9],
        s2=counts["G", 18],
        fpr=sum(n for (bank, _), n in counts.items() if bank == "F"),
        loads_after_final_gate=v["loads_after_last_gate"],
        references=v["qemu_matches"],
    )
    assert (
        meta["roi"]
        == sum(i["period"] for i in values)
        == meta["gate"] + meta["outside"]
    )
    return meta, values


def compare(kind):
    runs = {m: measured(kind, m) for m in MODES}
    raw = {m: runs[m][0] for m in MODES}
    result = dict(
        workload=kind, function_input=LABEL[kind], calls=raw["all"]["calls"]
    )
    for m in MODES:
        result[m] = raw[m]["roi"]
    best = min(result[m] for m in MODES)
    result["best"] = " ".join(m for m in MODES if result[m] == best)
    for m in MODES[:-1]:
        delta = result[m] - result["all"]
        result["saved_vs_" + m] = delta
        result["pct_vs_" + m] = 100 * delta / result[m]
    details = []
    for m in MODES[1:]:
        for b in MODES[: MODES.index(m)]:
            item = dict(workload=kind, baseline=b, variant=m)
            for k in ["roi", "gate", "outside"]:
                item[k + "_saved"] = raw[b][k] - raw[m][k]
                item[k + "_saved_pct"] = 100 * item[k + "_saved"] / raw[b][k]
            item["roi_per_call_saved"] = item["roi_saved"] / result["calls"]
            assert (
                item["gate_saved"] + item["outside_saved"] == item["roi_saved"]
            )
            details.append(item)
    windows = []
    for i in range(result["calls"]):
        row = dict(workload=kind, call=i + 1)
        for m in MODES:
            for k, v in runs[m][1][i].items():
                row[m + "_" + k] = v
        for k in ["gate", "outside", "period"]:
            row[k + "_saved_vs_s0"] = row["s0_" + k] - row["all_" + k]
        windows.append(row)
    assert (
        sum(r["period_saved_vs_s0"] for r in windows) == result["saved_vs_s0"]
    )
    return dict(
        overview=[result],
        measurements=list(raw.values()),
        comparisons=details,
        calls=windows,
    )


if __name__ == "__main__":
    assert __debug__
    args = sys.argv[1:] or list(WORK)
    results = [compare(k) for k in args]
    for t in results:
        print(t["overview"][0], flush=True)
    if tuple(args) == WORK:
        out = HERE / "results"
        out.mkdir(exist_ok=True)
        for table in results[0]:
            export(
                out / (table + ".csv"), [r for t in results for r in t[table]]
            )
