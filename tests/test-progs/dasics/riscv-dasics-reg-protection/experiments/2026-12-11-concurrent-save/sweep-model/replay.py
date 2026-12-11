# SPDX-License-Identifier: BSD-3-Clause
"""Run selected concurrent policies or recheck existing case output read-only."""

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from protocol import (
    BUDGET,
    case_spec,
    cpu_process,
    host_path,
    read,
    require,
    rows,
)

HERE = Path(__file__).resolve().parent
TABLES = HERE.parent


def check_budget(case, limit, retired, protected, expected):
    active, seen = {}, set()
    pending, charged, ops, same_tick = (
        Counter(),
        Counter(),
        Counter(),
        Counter(),
    )
    peak = 0
    last = -1
    for row in rows(case / "budget-events.csv"):
        tick, gen, sn, owner, pc, arch, phys, slot = (
            int(row[k], 0)
            for k in (
                "tick",
                "generation",
                "save_sn",
                "owner_sn",
                "pc",
                "arch",
                "phys",
                "slot",
            )
        )
        key, op = (gen, owner, pc, arch, phys), row["event"]
        require(
            gen in protected
            and row["tid"] == "0"
            and int(row["limit"]) == limit
            and tick >= last,
            row,
        )
        last = tick
        ops[op] += 1
        if op == "reserve":
            require(sn not in seen, row)
            active[sn] = key
            seen.add(sn)
            pending[gen] += 1
            same_tick[gen, tick] += 1
            peak = max(peak, pending[gen])
        elif op in ("charge", "cancel"):
            require(active.pop(sn) == key, row)
            pending[gen] -= 1
            if op == "charge":
                require(retired.pop(sn) == (owner, pc, arch, phys, slot), row)
                charged[gen] += 1
            else:
                require(sn not in retired, row)
        elif op == "blocked":
            require(limit >= 0 and charged[gen] + pending[gen] == limit, row)
        else:
            raise ValueError(row)
        require(
            int(row["charged"]) == charged[gen]
            and (limit < 0 or pending[gen] + charged[gen] <= limit),
            row,
        )
    require(
        not active and not retired,
        (case, "open reservations or unmatched charges"),
    )
    values = dict(
        reserve=ops["reserve"],
        cancel=ops["cancel"],
        charged=ops["charge"],
        peak_pending=peak,
        peak_same_tick=max(same_tick.values(), default=0),
        max_charged=max(charged.values(), default=0),
    )
    require(
        all(v == int(expected[k]) for k, v in values.items()),
        (case, values, expected),
    )


def check(case, spec, expected, fixed, budget, runs):
    recorded = read(case / "case.json")
    for key in (
        "group",
        "workload",
        "policy",
        "limit",
        "legacy",
        "markers",
        "argv",
        "cwd",
        "env",
    ):
        require(recorded[key] == spec[key], (case, key))
    cpu, proc = cpu_process(case / "m5out/config.json")
    require(
        proc["cmd"] == spec["argv"]
        and proc["cwd"] == spec["cwd"]
        and proc["env"] == spec["env"],
        (case, "guest strings"),
    )
    require(
        cpu["dasicsSaveProbe"] == (spec["policy"] not in ("off", "sw")),
        (case, "probe"),
    )
    # A raw directory may have moved after simulation.
    historical = Path(proc["executable"])
    require(
        str(historical) == spec["elf"]
        or host_path(runs, historical) == Path(spec["elf"]),
        (case, historical),
    )
    require((case / "simulator.exit").read_text().strip() == "0", case)
    matches = re.findall(
        r"Exiting @ tick (\d+) because exiting with last active thread context\. Guest exit code: 0",
        (case / "gem5.log").read_text(),
    )
    require(len(matches) == 1, (case, "guest exit"))
    for name in spec["outputs"]:
        require(
            (case / "work" / name).read_bytes()
            == (Path(spec["oracle"]) / name).read_bytes(),
            (case, name),
        )

    w = spec["workload"]
    first = start = None
    calls = gates = saves = loads = visit = 0
    joint_calls = []
    retired, protected = {}, set()
    for r in rows(case / "committed.csv"):
        k, label, tick = r["kind"], r["label"], int(r["tick"])
        if k == "marker":
            require(spec["markers"].get(label) == int(r["pc"], 0), (case, r))
        if budget:
            if k == "marker" and label in (
                "proreg_g",
                "setup_proreg_g",
                "chroma_proreg_g",
            ):
                protected.add(int(r["sn"]))
            elif k == "SAVE" and r["bank"] == "G":
                sn = int(r["sn"])
                require(sn not in retired, (case, sn))
                retired[sn] = tuple(
                    int(r[n], 0) for n in ("owner", "pc", "arch", "phys", "ea")
                )
        if w == "joint":
            if label == "heldout_mb_boundary":
                visit += 1
                if visit == 199:
                    first = tick
                if visit == 206:
                    gates = tick - first
            elif 199 <= visit < 206 and label in ("setup_gate", "chroma_gate"):
                joint_calls.append((visit, label.split("_")[0]))
            if not 199 <= visit < 206:
                continue
        elif k == "marker":
            if label == spec["start"] or (
                w == "strtok" and label.startswith("call_")
            ):
                require(start is None, (case, r))
                start = tick
                if first is None:
                    first = start
            if label == spec["end"] or (
                w == "strtok" and label.startswith("resume_")
            ):
                require(start is not None and start <= tick, (case, r))
                gates += tick - start
                calls += 1
                start = None
        saves += k == "SAVE"
        loads += k == "LOAD"
    require(start is None and first is not None, (case, "incomplete ROI"))
    roi = int(matches[0]) - first
    if w == "joint":
        oracle = [
            (int(r["visit"]), r["function"])
            for r in rows(runs / BUDGET / "reference/qemu-roi.csv")
        ]
        require(
            visit == 206 and joint_calls == oracle,
            (case, "QEMU macroblock sequence"),
        )
        roi, calls = gates, len(joint_calls)
    require(roi % 500 == gates % 500 == 0, (case, "clock alignment"))
    actual = dict(
        cycles=roi // 500,
        gate_cycles=gates // 500,
        calls=calls,
        save=saves,
        load=loads,
    )
    for key, value in actual.items():
        require(value == int(expected[key]), (case, key, value, expected[key]))
    if fixed:
        stats = re.findall(
            r"^system\.cpu\.numCycles\s+(\d+)\s",
            (case / "m5out/stats.txt").read_text(),
            re.M,
        )
        require(stats == [fixed["new_whole"]], (case, "whole cycles", stats))
        for key, col in (
            ("cycles", "new_roi"),
            ("gate_cycles", "new_gate_sum"),
            ("calls", "calls"),
            ("save", "new_SAVE"),
            ("load", "new_LOAD"),
        ):
            require(actual[key] == int(fixed[col]), (case, col))
    if budget:
        check_budget(case, spec["limit"], retired, protected, budget)
    return actual


def run(case, spec, build, runs):
    work = case / "work"
    work.mkdir(parents=True)
    for name in spec["inputs"]:
        shutil.copyfile(Path(spec["archivework"]) / name, work / name)
    if spec["workload"].startswith("huff-"):
        source = host_path(runs, spec["argv"][1])
        (case / "capture").mkdir()
        shutil.copyfile(source, case / "capture" / source.name)
    (case / "case.json").write_text(json.dumps(spec, indent=2) + "\n")
    cmd = [
        str(build / "model/build/RISCV_DASICS/gem5.opt"),
        "--listener-mode=off",
        "--outdir=" + str(case / "m5out"),
        str(HERE / "config.py"),
        "--workdir",
        str(work),
        "--stdout",
        str(work / spec["stdout"]),
        "--stderr",
        str(work / spec["stderr"]),
        spec["elf"],
        *spec["argv"][1:],
    ]
    env = dict(
        os.environ,
        SWEEP_BUILD=str(build),
        SWEEP_CASE=str(case),
        SWEEP_LEGACY_MODE=str(spec["legacy"]),
        DASICS_BUDGET=str(spec["limit"]),
        DASICS_BUDGET_EVENTS=str(case / "budget-events.csv"),
        LC_ALL="C",
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
    )
    with (case / "gem5.log").open("w") as log:
        rc = subprocess.run(
            cmd, cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT
        ).returncode
    (case / "simulator.exit").write_text(f"{rc}\n")
    require(rc == 0, (case, rc))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["inspect", "check", "run"])
    parser.add_argument(
        "--runs",
        type=Path,
        required=True,
        help="licensed historical build/runs archive",
    )
    parser.add_argument(
        "--cases",
        type=Path,
        help="new output root for run, existing cases/concurrent for check",
    )
    parser.add_argument("--build", type=Path, help="build.sh output")
    parser.add_argument("--group", choices=["adaptive", "budget", "delay"])
    parser.add_argument("--workload")
    parser.add_argument("--policy")
    parser.add_argument("--jobs", type=int, default=1, help="concurrent cases")
    args = parser.parse_args()
    if (
        args.jobs <= 0
        or (args.action != "inspect" and not args.cases)
        or (args.action == "run" and not args.build)
    ):
        parser.error(
            "positive --jobs, --cases for check/run, and --build for run are required"
        )
    runs = args.runs.resolve()
    matrix = [
        r
        for r in rows(TABLES / "compare/comparison.csv")
        if all(
            not getattr(args, k) or r[k] == getattr(args, k)
            for k in ("group", "workload", "policy")
        )
    ]
    require(matrix, "no matching policies")
    fixed = {
        (r["workload"], r["policy"]): r for r in rows(TABLES / "x/x-sweep.csv")
    }
    budgets = {
        (r["workload"], r["policy"]): r
        for r in rows(TABLES / "compare/budget-accounting.csv")
    }
    if args.action == "run":
        build = args.build.resolve()
        for p in (
            build / "model/build/RISCV_DASICS/gem5.opt",
            build / "observer.so",
        ):
            require(p.is_file(), p)
        args.cases.resolve().mkdir()  # Refuse to overwrite an earlier batch.

    def process(r):
        g, w, p = (r[k] for k in ("group", "workload", "policy"))
        spec = case_spec(runs, g, w, p)
        if args.action != "inspect":
            case = args.cases.resolve() / g / w / p
            if args.action == "run":
                run(case, spec, build, runs)
            values = check(
                case,
                spec,
                r,
                fixed[w, p] if g == "delay" else None,
                budgets[w, p] if g == "budget" else None,
                runs,
            )
            if args.action == "run":
                with (case / "checked.csv").open("w", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=values)
                    writer.writeheader()
                    writer.writerow(values)
        return g

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        counts = Counter(pool.map(process, matrix))
    print(args.action, "passed", sum(counts.values()), "cases", dict(counts))


if __name__ == "__main__":
    main()
