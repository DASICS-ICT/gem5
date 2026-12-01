# SPDX-License-Identifier: BSD-3-Clause
"""Measure full-call gate savings while shrinking the integer file at ROB=128."""

import argparse
import json
from concurrent.futures import (
    ThreadPoolExecutor,
    as_completed,
)
from pathlib import Path

from measure import (
    TEST_DIR,
    require,
    write_csv,
    write_json,
)
from prf_pressure_pair_layout import inspect_pair
from run_prf_call_pair import (
    COUNTS,
    INT_KEY,
    MODES,
    collect,
    compare_configs,
    full_directories,
    pool_windows,
    read_case,
)
from run_prf_pressure import run_simulation


def read_json(path):
    return json.loads(path.read_text())


def checked_case(
    directory, elf, labels, old_config, capacity, mode, k, replay
):
    """Keep every missing or unsuccessful call distinguishable from a zero gain."""
    try:
        if not replay:
            run_simulation(directory, elf, rob_entries=128, int_regs=capacity)
        call, cfg = read_case(
            directory, elf, labels, k, mode, 128, capacity, False
        )
        tag = f"{mode}-k{k}"
        compare_configs(
            {tag: old_config},
            {tag: cfg},
            directory / "config-diff.json",
            INT_KEY,
            128,
            capacity,
        )
        pool = pool_windows(
            {(mode, k): directory}, {mode: {k: labels}}, {tag: call}, capacity
        )[tag]
        result = dict(status="PASS", call=call, pool=pool)
    except (OSError, ValueError, KeyError, EOFError) as error:
        record = directory / "simulation.json"
        simulation = read_json(record) if record.is_file() else {}
        if simulation.get("timed_out"):
            status = "TIMEOUT"
        elif simulation.get("process_exit_code") not in (None, 0):
            status = "SIMULATION_FAILED"
        elif (directory / "run.log").is_file() and (
            "[OK] DASICS register protection: PRF pressure"
            not in (directory / "run.log").read_text().splitlines()
        ):
            status = "GUEST_INCOMPLETE"
        else:
            status = "VALIDATION_FAILED"
        result = dict(status=status, error=str(error))
    write_json(directory / "sweep-case.json", result)
    return result


def capacity_result(cases):
    rows = []
    for k in COUNTS:
        sw, hw = (cases[f"{mode}-k{k}"] for mode in ("sw", "hw"))
        row = dict(clobbered=k, status="UNPAIRED", saved_cycles=None)
        if sw["status"] == hw["status"] == "PASS":
            left, right = sw["call"], hw["call"]
            if (
                left["retired_instructions"] - right["retired_instructions"]
                == 34
            ):
                row.update(
                    status="PASS",
                    saved_cycles=left["cycles"] - right["cycles"],
                )
            else:
                row.update(
                    status="VALIDATION_FAILED",
                    error="Unexpected instruction delta",
                )
        rows.append(row)
    ok = all(r["status"] == "PASS" for r in rows)
    loss = rows[0]["saved_cycles"] - rows[1]["saved_cycles"] if ok else None
    return dict(
        status="PASS" if ok else "INCOMPLETE",
        cases=cases,
        calls=rows,
        savings_lost_cycles=loss,
    )


def csv_row(capacity, result):
    row = dict(integer_physical_registers=capacity, status=result["status"])
    for pair in result["calls"]:
        k = pair["clobbered"]
        for mode in ("sw", "hw"):
            tag = f"{mode}-k{k}"
            row[f"{mode}{k}_cycles"] = (
                result["cases"][tag].get("call", {}).get("cycles")
            )
        row[f"g{k}_cycles"] = pair["saved_cycles"]
    row["g0_minus_g12_cycles"] = result["savings_lost_cycles"]
    return row


def run(baseline_dir, batch, capacities, jobs, replay=False):
    require(1 <= jobs <= 20, "Choose between 1 and 20 parallel simulations")
    require(
        capacities
        and len(set(capacities)) == len(capacities)
        and all(48 <= p < 128 for p in capacities),
        "Specify distinct integer register capacities from 48 to 127",
    )
    capacities = sorted(capacities, reverse=True)
    build = TEST_DIR / "build/prf-pressure"
    hw = {k: build / f"k{k}.elf" for k in COUNTS}
    sw = {k: build / "software" / f"k{k}.elf" for k in COUNTS}
    elfs = {"sw": sw, "hw": hw}
    symbols = inspect_pair(hw, sw)
    dirs = full_directories(baseline_dir)
    baseline, configs = collect(dirs, elfs, symbols, 128, set(dirs.values()))
    archived = read_json(baseline_dir / "summary.json")
    require(
        all(archived.get(k) == v for k, v in baseline.items()),
        "128-register reference does not match its archived calls",
    )
    base_pools = pool_windows(dirs, symbols, baseline["cases"], 128)
    base_cases = {
        tag: dict(status="PASS", call=call, pool=base_pools[tag])
        for tag, call in baseline["cases"].items()
    }
    results = {128: capacity_result(base_cases)}

    batch.mkdir(parents=True, exist_ok=True)
    tasks = [
        (p, mode, k, batch / f"int{p}" / f"{mode}-k{k}")
        for p in capacities
        for mode in MODES
        for k in COUNTS
    ]
    if replay:
        require(
            all(d.is_dir() for _, _, _, d in tasks),
            "Missing archived case directory",
        )
    else:
        require(
            not any(d.exists() for _, _, _, d in tasks),
            "Use fresh case directories",
        )
    for p in capacities:
        (batch / f"int{p}").mkdir(exist_ok=True)
    cases = {p: {} for p in capacities}
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {}
        for p, mode, k, d in tasks:
            tag = f"{mode}-k{k}"
            f = pool.submit(
                checked_case,
                d,
                elfs[mode][k],
                symbols[mode][k],
                configs[tag],
                p,
                mode,
                k,
                replay,
            )
            futures[f] = p, tag
        for f in as_completed(futures):
            p, tag = futures[f]
            cases[p][tag] = f.result()
            print(f"INT={p} {tag}: {cases[p][tag]['status']}", flush=True)
            if len(cases[p]) == 4:
                results[p] = capacity_result(dict(sorted(cases[p].items())))
                write_json(batch / f"int{p}/summary.json", results[p])

    rows = [csv_row(p, results[p]) for p in (128, *capacities)]
    status = (
        "PASS"
        if all(row["status"] == "PASS" for row in rows)
        else "INCOMPLETE"
    )
    write_csv(batch / "summary.csv", rows, list(rows[0]))
    write_json(
        batch / "summary.json",
        dict(
            status=status,
            rob_entries=128,
            rows=rows,
            capacities={str(p): results[p] for p in (128, *capacities)},
        ),
    )
    return status == "PASS"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--int128-pair", type=Path, required=True)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--int-regs", nargs="+", type=int, required=True)
    parser.add_argument("--jobs", type=int, default=20)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    success = run(
        args.int128_pair.resolve(),
        args.batch.resolve(),
        args.int_regs,
        args.jobs,
        args.replay,
    )
    raise SystemExit(0 if success else 1)
