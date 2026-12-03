# SPDX-License-Identifier: BSD-3-Clause
"""Run paired software, no-borrow, s0-only and s0/s1 cold calls."""

import argparse
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from measure import (
    REPO,
    TEST_DIR,
    require,
    run_process,
    write_json,
)
from run_prf_pressure import (
    FLAGS,
    configuration,
    require_current_frame,
)


def run_case(directory, capacity, gate, candidates):
    elf = (
        TEST_DIR / "build/prf-dual" / ("sw.elf" if gate == "sw" else "hw.elf")
    )
    require_current_frame(elf)
    directory.mkdir()
    out = directory / "m5out"
    script, options = configuration(128, capacity)
    command = [
        str(REPO / "build/RISCV_DASICS/gem5.opt"),
        "--listener-mode=off",
        f"--outdir={out}",
        f"--debug-flags={FLAGS},IEW,IQ,LSQUnit",
        "--debug-file=debug.trace.gz",
        str(REPO / "configs/dasics" / script),
        *options,
        "--borrow-candidates",
        str(candidates),
        str(elf),
    ]
    result = run_process(directory, command, 300)
    write_json(directory / "simulation.json", result)
    log = (directory / "run.log").read_text()
    require(
        result["process_exit_code"] == 0
        and not result["timed_out"]
        and "[OK] DASICS register protection: PRF pressure" in log.splitlines()
        and "because semi:ADP_Stopped_ApplicationExit." in log,
        f"Guest validation failed; see {directory / 'run.log'}",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    args = parser.parse_args()
    batch = args.batch.resolve()
    batch.mkdir(exist_ok=True, parents=True)
    require(
        not any((batch / f"int{n}").exists() for n in (56, 57)),
        "Choose a batch without previous simulation output",
    )
    subprocess.run(
        ["make", "-j2", "-C", str(TEST_DIR / "src"), "prf-dual"], check=True
    )
    completed = []
    for capacity in (56, 57):
        root = batch / f"int{capacity}"
        root.mkdir()
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [
                pool.submit(run_case, root / gate, capacity, gate, count)
                for gate, count in (
                    ("sw", 0),
                    ("off", 0),
                    ("s0", 1),
                    ("s01", 2),
                )
            ]
            for job in jobs:
                job.result()
        completed.append(str(capacity))
        # Verify this capacity before moving on to the neighbouring point.
        subprocess.run(
            [
                sys.executable,
                "-B",
                str(TEST_DIR / "analyze_prf_dual_borrow.py"),
                str(batch),
                "--int-regs",
                *completed,
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
