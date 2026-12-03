# SPDX-License-Identifier: BSD-3-Clause
"""Pair the same three-source FP call with borrowing off and on."""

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

GUEST_SRC = TEST_DIR.parent / "riscv-dasics-save-prefix/src"


def simulate(batch, elf, capacity, enabled):
    case = batch / f"fp{capacity}" / ("on" if enabled else "off")
    case.mkdir(parents=True)
    out = case / "m5out"
    cmd = [
        str(REPO / "build/RISCV_DASICS/gem5.opt"),
        "--listener-mode=off",
        f"--outdir={out}",
        "--debug-flags=O3RegPressure,IEW,IQ,LSQUnit,FreeList,ClassicCachePath,HWPrefetch",
        "--debug-file=trace.gz",
        str(GUEST_SRC / "config.py"),
        "--float-regs",
        str(capacity),
    ]
    if not enabled:
        cmd.append("--no-borrow")
    run = run_process(case, [*cmd, str(elf)], 90)
    write_json(case / "simulation.json", run)
    log = (case / "run.log").read_text()
    require(
        run["process_exit_code"] == 0
        and not run["timed_out"]
        and "[OK] DASICS register protection: normal" in log.splitlines()
        and "because semi:ADP_Stopped_ApplicationExit." in log,
        f"Guest validation failed; see {case / 'run.log'}",
    )


def measure_batch(batch):
    batch.mkdir(parents=True, exist_ok=True)
    elf = batch / "guest.elf"
    require(
        not any((batch / f"fp{n}").exists() for n in (48, 160)),
        "Use a batch without previous simulation output",
    )
    subprocess.run(
        ["make", "-C", str(GUEST_SRC), "-j2", "fpr-borrow-roi", f"OUT={elf}"],
        check=True,
    )
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [
            pool.submit(simulate, batch, elf, n, enabled)
            for n in (48, 160)
            for enabled in (False, True)
        ]
        for job in jobs:
            job.result()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    batch = parser.parse_args().batch.resolve()
    measure_batch(batch)
    subprocess.run(
        [
            sys.executable,
            "-B",
            str(TEST_DIR / "analyze_fp_borrow_roi.py"),
            str(batch),
        ],
        check=True,
    )


if __name__ == "__main__":
    main()
