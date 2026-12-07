# SPDX-License-Identifier: BSD-3-Clause
"""Compare the software gate and the two hardware gates on archived measurements."""

import csv
import json
import os
import re
import subprocess
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = Path(os.environ["DASICS_REAL_BATCH"]).resolve()
GATES = ("sw", "off", "on")
TRACE = re.compile(r"^(\d+): .*?retired pc=(0x[0-9a-f]+) count=(\d+)$")
STATS = (
    "numCycles",
    "commitStats0.numInsts",
    "commitStats0.numLoadInsts",
    "commitStats0.numStoreInsts",
    "rename.fullRegistersEvents",
    "rename.status::Blocked",
    "rename.ROBFullEvents",
    "iew.lsqFullEvents",
    "commit.branchMispredicts",
    "fetchStats0.icacheStallCycles",
    "dcache.demandMisses::total",
    "icache.demandMisses::total",
    "commit.commitNonSpecStalls",
    "rename.status::SerializeStall",
)


def trace(path):
    times = defaultdict(list)
    with path.open() as stream:
        for line in stream:
            m = TRACE.match(line)
            if m:
                tick, pc, occurrence = m.groups()
                buf = times[int(pc, 16)]
                assert len(buf) + 1 == int(occurrence)
                buf.append(int(tick))
    return times


def read_stats(folder):
    stats = {}
    for line in (folder / "stats.txt").read_text().splitlines():
        fields = line.split()
        if fields and fields[0].startswith("system.cpu."):
            k = fields[0].removeprefix("system.cpu.")
            if k in STATS:
                stats[k] = int(fields[1])
    assert stats["numCycles"] > 0
    return stats


def write(name, rows):
    with (HERE / name).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def compare(case, scope, phase, vals):
    return dict(
        case=case,
        scope=scope,
        phase=phase,
        **vals,
        off_minus_sw=vals["off"] - vals["sw"],
        on_minus_sw=vals["on"] - vals["sw"],
    )


def summary_markers(root, mode):
    report = json.loads(
        (root / "runs" / mode / "raw-summary.json").read_text()
    )
    m5 = root / "runs" / mode / "m5out"
    marks = trace(m5 / "retire.log")[int(report["original_reject_pc"], 16)]
    assert len(marks) == 124995
    stats = read_stats(m5)
    v = report["stats"]
    tail = json.loads((root / "comparison.json").read_text())["cycles"][
        "gate_to_guest_exit_cycles"
    ][mode]
    points = {
        "process_start": 0,
        "gate": v["sort_gate"],
        "body": v["b_main_sort"],
        "first_hot": marks[0],
        "last_hot": marks[-1],
        "return_gate": v["gate_return"],
        "ret": v["gate_ret"],
        "checked_exit": v["sort_gate"] + tail * 500,
    }
    segments = {}
    for a, b in zip(points, list(points)[1:]):
        dt = points[b] - points[a]
        assert dt % 500 == 0
        segments[a + "__" + b] = dt // 500
    assert (
        sum(segments[n] for n in list(segments)[1:-1]) == report["gate_cycles"]
    )
    return segments, stats


def symbols(elf):
    txt = subprocess.check_output(
        ["riscv64-linux-gnu-nm", "-n", elf], text=True
    )
    return {
        a[2]: int(a[0], 16)
        for row in txt.splitlines()
        if len(a := row.split()) == 3
    }


def h264(root, kind, mode, selection=None):
    m5 = root / mode / "m5out"
    ticks = trace(m5 / "retire.log")
    sym = symbols(root / "guest" / ("sw.elf" if mode == "sw" else "hw.elf"))
    stages = {
        k: ticks[sym[s]]
        for k, s in [
            ("gate_call", "gate_call"),
            ("body", "b_h264_" + kind),
            ("return_gate", "gate_return"),
            ("ret", "gate_ret"),
        ]
    }
    with (root / mode / "windows.csv").open() as f:
        windows = list(csv.DictReader(f))
    n = len(windows)
    assert all(len(p) == n for p in stages.values())
    key = "caller_call"
    stages = {
        key: [int(w["start_tick"]) for w in windows],
        **stages,
        "caller_resume": [int(w["end_tick"]) for w in windows],
    }
    stages["process_start"] = [0]
    per_stage = {}
    core_keys = list(stages)[:-1]
    for a, b in zip(core_keys, core_keys[1:]):
        values = [
            (y - x) // 500 for x, y in zip(stages[a], stages[b], strict=True)
        ]
        assert all(i >= 0 for i in values)
        per_stage[a + "__" + b] = (
            sum(values[i] for i in selection)
            if selection is not None
            else sum(values)
        )
    full = read_stats(m5)
    if selection is not None:
        assert sum(per_stage.values()) == sum(
            int(windows[i]["cycles"]) for i in selection
        )
    else:
        assert sum(per_stage.values()) == sum(
            int(w["cycles"]) for w in windows
        )
        per_stage["outside_all_windows"] = full["numCycles"] - sum(
            per_stage.values()
        )
    return per_stage, full


phase_rows = []
stats_rows = []
for name, folder, kind in [
    ("mainSort_input.program", "bzip-main-sort", None),
    ("mainSort_dryer.jpg", "bzip-main-sort/dryer", None),
    ("dct_luma_16x16", "h264-dct", "dct"),
    ("find_distortion", "h264-dist", "dist"),
]:
    root = BASE / folder
    runs = {
        g: (h264(root, kind, g) if kind else summary_markers(root, g))
        for g in GATES
    }
    for key in runs["sw"][0]:
        vals = {g: runs[g][0][key] for g in GATES}
        phase_rows.append(compare(name, "sum_cycles", key, vals))
    for key in STATS:
        vals = {g: runs[g][1].get(key, 0) for g in GATES}
        stats_rows.append(compare(name, "whole_process_prefix", key, vals))
write("software-gate-phases.csv", phase_rows)
write("software-gate-counters.csv", stats_rows)

dct = BASE / "h264-dct"
with (dct / "paired-calls.csv").open() as f:
    calls = list(csv.DictReader(f))
faster = {
    i
    for i, r in enumerate(calls)
    if int(r["sw"]) < min(int(r["off"]), int(r["on"]))
}
groups = []
for group, ids in (
    ("sw_strictly_faster_than_both", faster),
    ("remaining", set(range(len(calls))) - faster),
):
    runs = {g: h264(dct, "dct", g, ids)[0] for g in GATES}
    for key in runs["sw"]:
        row = compare(
            "dct_luma_16x16", group, key, {g: runs[g][key] for g in GATES}
        )
        row["calls"] = len(ids)
        groups.append(row)
write("software-gate-dct-cohorts.csv", groups)
