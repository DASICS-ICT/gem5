# SPDX-License-Identifier: BSD-3-Clause
"""Verify the new readout on the original two mixed-bank controls."""

import csv
import filecmp
import os
import re
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
dest = root / sys.argv[1]
dest.mkdir()
plans = dest / "plans"
plans.mkdir()
old = root.parent / "20261213-capture-x-k-01"
guest = (
    root.parent
    / "20261213-all-scalar-capture-01/test06/limits/checks/guests/mix.elf"
)
model = root / "model"
for version in ("C12", "C13"):
    d = dest / version
    d.mkdir()
    with (plans / (version + ".txt")).open("x") as stream:
        for j in range(256):
            print(j + 1, j * 50000000, j * 50000000 + 49999000, file=stream)
    env = os.environ | dict(
        XK_RELEASE="capture",
        XK_K=version[-1],
        XK_X="1",
        XK_LOG=str(d / "xk.csv"),
        IQFU_PLANS=str(plans),
    )
    cmd = [
        model / "build/RISCV_DASICS/gem5.opt",
        "--listener-mode=off",
        f"--outdir={d}",
        "--debug-flags=O3RegPressure",
        "--debug-file=events.gz",
        model
        / "tests/test-progs/dasics/riscv-dasics-save-prefix/src/config.py",
        "--float-regs",
        "48",
        guest,
    ]
    with (d / "run.log").open("x") as out:
        rc = subprocess.run(
            cmd,
            env=env,
            cwd=model,
            stdout=out,
            stderr=subprocess.STDOUT,
            timeout=90,
        ).returncode
    (d / "exit-code").write_text(str(rc) + "\n")
    assert rc == 0
    ref = old / "checks/attest01" / version / "mix"
    assert filecmp.cmp(ref / "xk.csv", d / "xk.csv", shallow=False)

    def exit_tick(sub):
        return int(
            re.search(r"Exiting @ tick (\d+)", (sub / "run.log").read_text())[
                1
            ]
        )

    assert exit_tick(ref) == exit_tick(d)
    assert (
        "[OK] DASICS register protection: normal"
        in (d / "run.log").read_text()
    )
    with (d / "xk.csv.iqfu").open() as f:
        counts = {}
        for record in csv.DictReader(f):
            assert None not in record and record["width"] == "16"
            e = record["event"]
            counts[e] = counts.get(e, 0) + 1
    assert counts["grant"] > 0 and counts["dispatch"] >= counts["grant"]
    assert counts["begin"] == counts["end"]
    print(
        version,
        "PASS mixed controls, exact budget ledger and exit tick",
        exit_tick(d),
        counts,
    )
