# SPDX-License-Identifier: BSD-3-Clause
"""Compare eleven overwritten A mappings with the two measured boundary controls."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from measure import (
    TEST_DIR,
    require,
    write_csv,
    write_json,
)
from prf_pressure_pair_layout import inspect_pair
from prf_pressure_pool import pressure_window
from run_prf_call_pair import (
    MODES,
    read_case,
)
from run_prf_pressure import run_simulation


def run(downsweep, batch, replay=False):
    choices = (0, 11, 12)
    capacities = (57, 56)
    images = TEST_DIR / "build/prf-pressure"
    elfs = {
        mode: {k: directory / f"k{k}.elf" for k in choices}
        for mode, directory in (("hw", images), ("sw", images / "software"))
    }
    symbols = inspect_pair(elfs["hw"], elfs["sw"])
    baseline = {}
    for p in capacities:
        (baseline[p],) = downsweep.glob(f"*/int{p}/summary.json")
        require(
            json.loads(baseline[p].read_text())["status"] == "PASS",
            f"Expected a passing INT={p} reference",
        )
        (batch / f"int{p}").mkdir(parents=True, exist_ok=True)
    if not replay:
        jobs = [
            (batch / f"int{p}/{m}-k11", elfs[m][11], p)
            for p in capacities
            for m in MODES
        ]
        require(all(not d.exists() for d, _, _ in jobs), "Use a fresh batch")
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [
                pool.submit(run_simulation, d, elf, 128, p)
                for d, elf, p in jobs
            ]
            for f in futures:
                f.result()

    rows, cases = [], {}
    for p in capacities:
        old = json.loads(baseline[p].read_text())["cases"]
        reference_config = None
        for k in choices:
            pair = {}
            for mode in MODES:
                key = f"{mode}-k{k}"
                archived = k != 11
                source = baseline[p].parent if archived else batch / f"int{p}"
                d = source / key
                call, cfg = read_case(
                    d,
                    elfs[mode][k],
                    symbols[mode][k],
                    k,
                    mode,
                    128,
                    p,
                    archived,
                    tail_timing=True,
                )
                if reference_config is None:
                    reference_config = cfg
                require(
                    cfg == reference_config,
                    f"Model configuration mismatch at {p}/{key}",
                )
                trace = d / "m5out/debug.trace.gz"
                pressure = pressure_window(trace, symbols[mode][k], call, p)
                if archived:
                    require(
                        all(
                            call[name] == value
                            for name, value in old[key]["call"].items()
                        )
                        and pressure == old[key]["pool"],
                        f"Archived {p}/{key} differs",
                    )
                held = 0
                if mode == "hw":
                    record = json.loads((d / "result.json").read_text())
                    held = record["delayed_before_response"]
                    require(
                        held == len(record["held_before_response"]),
                        "Inconsistent held count",
                    )
                pair[mode] = call
                cases[f"int{p}/{key}"] = dict(
                    call=call, pool=pressure, held_before_response=held
                )
            sw, hw = pair["sw"], pair["hw"]
            require(
                sw["retired_instructions"] - hw["retired_instructions"] == 34,
                "Unexpected difference in retired gate instructions",
            )
            rows.append(
                dict(
                    int_regs=p,
                    clobbered=k,
                    sw_cycles=sw["cycles"],
                    hw_cycles=hw["cycles"],
                    gain=sw["cycles"] - hw["cycles"],
                    hw_held_before_response=cases[f"int{p}/hw-k{k}"][
                        "held_before_response"
                    ],
                    hw_last_write_rename_after_response=hw[
                        "response_to_last_write_rename_cycles"
                    ],
                    hw_last_write_retire_after_response=hw[
                        "response_to_last_write_retire_cycles"
                    ],
                )
            )
    write_csv(batch / "comparison.csv", rows, list(rows[0]))
    write_json(
        batch / "summary.json",
        dict(status="PASS", rob_entries=128, rows=rows, cases=cases),
    )
    print(
        "PASS: four new calls paired with the 0/12 boundary references.",
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--downsweep", type=Path, required=True)
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    run(args.downsweep.resolve(), args.batch.resolve(), args.replay)
