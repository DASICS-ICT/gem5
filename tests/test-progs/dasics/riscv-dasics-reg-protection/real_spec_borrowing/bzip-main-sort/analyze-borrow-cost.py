# SPDX-License-Identifier: BSD-3-Clause
"""Pair observed retirement boundaries and summarize prefix lifetimes and counters."""

import csv
import json
import re
from collections import Counter
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent
STATS = {
    "system.cpu.numCycles": "cycles",
    "system.cpu.commitStats0.numInsts": "instructions",
    "system.cpu.commitStats0.numOps": "operations",
    "system.cpu.commitStats0.numLoadInsts": "loads",
    "system.cpu.commitStats0.numStoreInsts": "stores",
    "system.cpu.rename.fullRegistersEvents": "events",
    "system.cpu.rename.ROBFullEvents": "events",
    "system.cpu.rename.status::SerializeStall": "cycles",
    "system.cpu.rename.status::Blocked": "cycles",
    "system.cpu.fetchStats0.icacheStallCycles": "cycles",
    "system.cpu.commit.branchMispredicts": "events",
    "system.cpu.iew.memOrderViolationEvents": "events",
    "system.cpu.iew.iqFullEvents": "events",
    "system.cpu.iew.lsqFullEvents": "events",
    "system.cpu.idleCycles": "cycles",
    "system.cpu.icache.demandMisses::total": "events",
    "system.cpu.dcache.demandMisses::total": "events",
    "system.cpu.dcache.demandMissLatency::total": "summed request latency (ticks)",
    "system.l20.demandMisses::total": "events",
    "system.l21.demandMisses::total": "events",
    "system.l30.demandMisses::total": "events",
    "system.l31.demandMisses::total": "events",
}


def rows(file):
    with file.open() as stream:
        return list(csv.DictReader(stream))


def csv_out(name, data):
    with (ROOT / name).open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=data[0])
        writer.writeheader()
        writer.writerows(data)


def cycles(tick):
    assert tick % 500 == 0
    return tick // 500


def hot_pc_ticks(out, pc):
    expr = re.compile(rf"^(\d+): .*retired pc={pc} count=(\d+)$")
    result = []
    with (out / "retire.log").open() as stream:
        for line in stream:
            hit = expr.match(line.rstrip())
            if hit:
                assert int(hit[2]) == len(result) + 1
                result.append(int(hit[1]))
    return result


def boundaries(root, mode):
    summary = json.loads(
        (root / "runs" / mode / "raw-summary.json").read_text()
    )
    out = root / "runs" / mode / "m5out"
    stats = {
        cols[0]: cols[1]
        for line in (out / "stats.txt").read_text().splitlines()
        if len(cols := line.split()) >= 2
    }
    total = json.loads((root / "comparison.json").read_text())["cycles"][
        "gate_to_guest_exit_cycles"
    ][mode]
    ticks = hot_pc_ticks(out, summary["original_reject_pc"])
    assert len(ticks) == 124995
    v = summary["stats"]
    table = dict(
        start=0,
        gate=v["sort_gate"],
        callee=v["b_main_sort"],
        first_hot=ticks[0],
        last_hot=ticks[-1],
        gate_return=v["gate_return"],
        gate_ret=v["gate_ret"],
        checked_exit=v["sort_gate"] + 500 * total,
    )
    return table, ticks, {k: int(stats[k]) for k in STATS}


all_phases, all_stats, all_prefix, hot_report, prefix_report = (
    [],
    [],
    [],
    {},
    {},
)
for name, root in [("input.program 5", ROOT), ("dryer.jpg 2", ROOT / "dryer")]:
    ref, old_hot, old_stats = boundaries(root, "off")
    run, new_hot, new_stats = boundaries(root, "on")
    for start, end in zip(list(run)[:-1], list(run)[1:]):
        a = cycles(ref[end] - ref[start])
        b = cycles(run[end] - run[start])
        all_phases.append(
            dict(
                input=name,
                start=start,
                end=end,
                off_cycles=a,
                on_cycles=b,
                on_minus_off_cycles=b - a,
            )
        )
    for k, unit in STATS.items():
        all_stats.append(
            dict(
                input=name,
                scope="process start to checked exit",
                stat=k,
                unit=unit,
                off=old_stats[k],
                on=new_stats[k],
                on_minus_off=new_stats[k] - old_stats[k],
            )
        )
    hot_dif = [
        cycles(on - off) for off, on in zip(old_hot, new_hot, strict=True)
    ]
    hot_report[name] = dict(
        hits=len(hot_dif),
        first_changed_occurrence=next(
            (n for n, x in enumerate(hot_dif, 1) if x != 0), None
        ),
        first_delta=hot_dif[0],
        last_delta=hot_dif[-1],
        ahead=sum(x < 0 for x in hot_dif),
        behind=sum(x > 0 for x in hot_dif),
        minimum=min(hot_dif),
        maximum=max(hot_dif),
    )
    events = rows(root / "runs/on/m5out/prefix-events.csv")
    issued = {
        (e["sn"], e["kind"]): e for e in events if e["stage"] == "inject"
    }
    retired = {
        (e["sn"], e["kind"]): e for e in events if e["stage"] == "retire"
    }
    borrowers = {
        e["sn"]: e for e in rows(root / "runs/on/m5out/borrower-retire.csv")
    }
    counts = Counter()
    real_save_latencies = []
    for key, ev in issued.items():
        t = int(ev["tick"])
        first_stage = next(
            (
                f"{a}_to_{b}"
                for a, b in zip(list(run)[:-1], list(run)[1:])
                if run[a] < t <= run[b]
            ),
            None,
        )
        assert first_stage
        saved = retired.get(key)
        own = borrowers.get(ev["owner"]) if ev["kind"] == "SAVE" else None
        if own:
            assert saved and ev["pc"] == own["pc"]
        lifetime = cycles(int(saved["tick"]) - t) if saved else None
        if ev["kind"] == "SAVE" and saved:
            real_save_latencies.append(lifetime)
        counts[(first_stage, ev["kind"], bool(saved))] += 1
        all_prefix.append(
            dict(
                input=name,
                sn=ev["sn"],
                kind=ev["kind"],
                arch=ev["arch"],
                owner=ev["owner"],
                pc=ev["pc"],
                injection_phase=first_stage,
                inject_tick=t,
                retire_tick=saved["tick"] if saved else "",
                inject_to_retire_cycles=lifetime,
                first_consumer_retire_tick=own["tick"] if own else "",
                save_commit_to_borrower_commit_cycles=(
                    cycles(int(own["tick"]) - int(saved["tick"]))
                    if own
                    else ""
                ),
            )
        )
    prefix_report[name] = dict(
        save_commit_latency_median=median(real_save_latencies),
        by_injection_phase={str(k): v for k, v in counts.items()},
    )
csv_out("borrow-cost-phases.csv", all_phases)
csv_out("borrow-cost-stats.csv", all_stats)
csv_out("borrow-cost-prefixes.csv", all_prefix)
(ROOT / "borrow-cost-summary.json").write_text(
    json.dumps(dict(hot=hot_report, prefix=prefix_report), indent=2) + "\n"
)
