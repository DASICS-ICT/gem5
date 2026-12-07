# SPDX-License-Identifier: BSD-3-Clause
"""Measure one Foreman workload with the same protected ELF as the fixed sweep."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASE = HERE.parents[1]
REPO = next(
    p for p in CASE.parents if (p / "configs/spec/spec_platform.py").is_file()
)
sys.path.insert(0, str(REPO / "tests/test-progs/spec"))
import run as spec


def run(batch, name, policy):
    reference = (
        Path(os.environ["DASICS_REAL_BATCH"]).resolve() / f"h264-{name}"
    )
    old = json.loads((reference / "on/command.json").read_text())
    markers = dict(
        old[i + 1].split("=", 1)
        for i, key in enumerate(old)
        if key == "--retired-pc"
    )
    start = markers.pop("start")
    end = markers.pop("end")
    body = markers.pop(f"b_h264_{name}")
    app = (
        Path(os.environ.get("V5_SPEC_ROOT", REPO / "tests/test-progs/spec"))
        / "riscv-h264ref"
    )
    run_dir = batch / name / policy
    run_dir.mkdir(parents=True, exist_ok=False)
    work = run_dir / "work"
    spec.prepare_workdir(app, "test", work, None)
    (invocation,) = json.loads((app / "workload.json").read_text())["sizes"][
        "test"
    ]["runs"]
    digest = f"protected-{name}-checks.csv"
    calls = 256 if name == "dct" else 1
    if (
        len((reference / "ref/work" / digest).read_bytes().splitlines())
        != calls
    ):
        raise ValueError(f"Incorrect QEMU reference call count: {name}")
    args = [
        sys.executable,
        "-B",
        HERE.parent / "real_functions/common/run.py",
        "--policy",
        policy,
        "--case",
        run_dir,
        "--work",
        work,
        "--elf",
        reference / "guest/hw.elf",
        "--start",
        start,
        "--end",
        end,
        "--body",
        body,
        "--calls",
        str(calls),
        "--check-file",
        f"{digest}={reference / 'ref/work' / digest}",
    ]
    for key, value in markers.items():
        args.extend(("--mark", f"{key}={value}"))
    subprocess.run([*args, "--", *invocation["argv"]], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("function", choices=("dct", "dist"))
    parser.add_argument("policy", choices=("0", "1", "adaptive"))
    args = parser.parse_args()
    run(args.batch.resolve(), args.function, args.policy)
