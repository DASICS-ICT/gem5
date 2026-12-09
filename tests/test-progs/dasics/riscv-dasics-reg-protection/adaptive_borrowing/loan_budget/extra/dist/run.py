# SPDX-License-Identifier: BSD-3-Clause
"""Measure the first complete find_distortion call on the official Foreman test input."""

import argparse
import csv
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

BATCH = Path(__file__).resolve().parent
COMMON = BATCH.parent / "common"
ROOT = Path(os.environ["GEM5_REPO_DIR"]).resolve()
SOURCE = Path(os.environ["DASICS_REAL_BATCH"]).resolve() / "h264-dist/guest"
SIM = (
    Path(os.environ["DASICS_LOAN_BUDGET_BATCH"]).resolve()
    / "model/build/RISCV_DASICS/gem5.opt"
)
APP = Path(os.environ["V5_SPEC_ROOT"]).resolve() / "riscv-h264ref"
CHECKS = "protected-dist-checks.csv"
sys.path[:0] = [str(COMMON), str(ROOT / "tests/test-progs/spec")]

from check import MODES, inspect
from run import prepare_workdir


def guest_args():
    args = json.loads((APP / "workload.json").read_text())["sizes"]["test"][
        "runs"
    ][0]["argv"]
    if args != ["-d", "foreman_test_encoder_baseline.cfg"]:
        raise ValueError(f"Unexpected test input: {args}")
    return args


def reference():
    work = BATCH / "reference/work"
    if not (work.parent / "OK").exists():
        prepare_workdir(APP, "test", work, None)
        with (work.parent / "qemu.log").open("w") as log:
            subprocess.run(
                ["qemu-riscv64", SOURCE / "ref.elf", *guest_args()],
                cwd=work,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
    if (work / CHECKS).read_text().strip() != "1,489304a0,46f0d200,46a6fc00":
        raise ValueError(f"Incorrect QEMU first-call result at {work}")
    (work.parent / "OK").touch()


def result(mode):
    case = BATCH / "cases" / mode
    ref = BATCH / "reference/work" / CHECKS
    if (case / "work" / CHECKS).read_bytes() != ref.read_bytes():
        raise ValueError(f"{case}: guest output differs from QEMU")
    key = "sw" if mode == "sw" else "hw"
    markers = json.loads((BATCH / "guest" / f"{key}-markers.json").read_text())
    row = inspect(case, mode, markers, markers["body_lo"], markers["body_hi"])
    if row["unmatched_retired_save"] or row["outstanding_slots_without_load"]:
        raise ValueError(f"{case}: SAVE/borrower/LOAD pairing is incomplete")
    row.update(
        input=guest_args()[1], function="find_distortion", digest_matches=True
    )
    return row


def timestamp(path):
    path.write_text(datetime.now().astimezone().isoformat() + "\n")


def run_case(mode):
    case = BATCH / "cases" / mode
    if (case / "exit-code").exists() and (
        case / "exit-code"
    ).read_text().strip() == "0":
        result(mode)
        return
    case.mkdir(parents=True)
    timestamp(case / "started_at")
    try:
        work = case / "work"
        prepare_workdir(APP, "test", work, None)
        key = "sw" if mode == "sw" else "hw"
        elf = SOURCE / "sw.elf" if mode == "sw" else BATCH / "guest/hw.elf"
        cmd = [
            str(SIM),
            "--listener-mode=off",
            f"--outdir={case / 'm5out'}",
            str(COMMON / "config.py"),
            "--workdir",
            str(work),
            "--stdout",
            str(work / "stdout"),
            "--stderr",
            str(work / "stderr"),
            str(elf),
            *guest_args(),
        ]
        env = os.environ | dict(
            EXTRA_MODE=mode,
            DASICS_BUDGET=str(MODES[mode]),
            EXTRA_GUEST_SYMBOLS=str(BATCH / "guest" / f"{key}-markers.json"),
            DASICS_BUDGET_EVENTS=str(case / "budget-events.csv"),
        )
        (case / "command.json").write_text(json.dumps(cmd, indent=2) + "\n")
        with (case / "gem5.log").open("w") as log:
            subprocess.run(
                cmd,
                cwd=work,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
                check=True,
            )
        (case / "guest.exit").write_text("0\n")
        row = result(mode)
        (case / "result.json").write_text(json.dumps(row, indent=2) + "\n")
    except Exception:
        (case / "exit-code").write_text("1\n")
        raise
    finally:
        timestamp(case / "finished_at")
    (case / "exit-code").write_text("0\n")
    print(mode, row["window_cycles"], row["gate_to_exit_cycles"], flush=True)


def summarize():
    rows = [result(mode) for mode in MODES]
    keys = (
        "function",
        "input",
        "mode",
        "calls",
        "window_cycles",
        "gate_to_exit_cycles",
        "retired_save",
        "retired_borrower",
        "retired_load",
        "outstanding_slots_without_load",
        "unmatched_retired_save",
        "blocked",
    )
    output = BATCH / "comparison.csv"
    with output.open("w", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=(
                *keys,
                "saved_vs_sw",
                "saved_vs_previous",
                "window_saved_vs_sw",
            ),
            lineterminator="\n",
        )
        writer.writeheader()
        for i, row in enumerate(rows):
            total = row["gate_to_exit_cycles"]
            writer.writerow(
                {
                    **{k: row[k] for k in keys},
                    "saved_vs_sw": rows[0]["gate_to_exit_cycles"] - total,
                    "saved_vs_previous": (
                        rows[i - 1]["gate_to_exit_cycles"] - total
                        if i > 1
                        else ""
                    ),
                    "window_saved_vs_sw": rows[0]["window_cycles"]
                    - row["window_cycles"],
                }
            )
    print(output.read_text(), end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("reference", "run", "check"))
    parser.add_argument("modes", nargs="*")
    args = parser.parse_args()
    if args.action == "reference":
        reference()
    elif args.action == "check":
        summarize()
    else:
        modes = args.modes or list(MODES)
        if set(modes) - MODES.keys() or len(set(modes)) != len(modes):
            parser.error(f"Choose distinct modes from {', '.join(MODES)}")
        with ThreadPoolExecutor(max_workers=len(modes)) as pool:
            list(pool.map(run_case, modes))
