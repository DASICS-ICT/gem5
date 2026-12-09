# SPDX-License-Identifier: BSD-3-Clause
"""Prepare the paired Foreman controls and run named per-call budget cases."""

import argparse
import csv
import filecmp
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src/cpu/o3/cpu.cc").is_file())
SUITE = REPO / "tests/test-progs/dasics/riscv-dasics-reg-protection"
SPEC = REPO / "tests/test-progs/spec"
JOINT = SUITE / "adaptive_borrowing/real_functions/joint"
sys.path[:0] = [str(SPEC), str(JOINT), str(HERE.parent / "analysis")]

from heldout_run import (
    held_visits,
    symbols,
)
from run import prepare_workdir
from verify import (
    MODES,
    doc,
    ref_inputs,
    require,
)

INPUT_ARGS = ["-d", "foreman_test_encoder_baseline.cfg"]
OUTPUTS = ("heldout-meta.txt", "heldout-output.bin")


def timestamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def prepare(batch, prior, app):
    require(
        doc(prior / "heldout-summary.json")["status"] == "PASS",
        "Incomplete five-policy held-out reference",
    )
    require(
        all(
            (prior / p / "exit-code").read_text().strip() == "0"
            for p in ("reference", "plain", "sw", "immediate")
        ),
        "Missing or failed reference run",
    )
    workload = doc(app / "workload.json")["sizes"]["test"]["runs"]
    require(
        len(workload) == 1 and workload[0]["argv"] == INPUT_ARGS,
        "Expected the official Foreman test command",
    )
    golden = prior / "reference/work"
    require(
        held_visits(golden / "heldout-meta.txt") == (199, 206),
        "Wrong QEMU boundaries",
    )
    for name in ("all", "test"):
        inputs = app / "data" / name / "input"
        for path in inputs.rglob("*"):
            if path.is_file():
                require(
                    filecmp.cmp(
                        path, golden / path.relative_to(inputs), shallow=False
                    ),
                    f"Foreman reference input differs: {path.name}",
                )
    with (
        (prior / "reference/qemu-roi.csv").open() as ref,
        (prior / "plain/qemu-roi.csv").open() as plain,
    ):
        require(
            list(csv.DictReader(ref)) == list(csv.DictReader(plain)),
            "Original and isolated QEMU call order differs",
        )
    copy = batch / "reference/work"
    copy.mkdir(parents=True)
    for name in OUTPUTS:
        shutil.copyfile(golden / name, copy / name)
    for relative in ("reference/qemu-roi.csv", "roi-boundaries.json"):
        shutil.copyfile(prior / relative, batch / relative)
    _, calls = ref_inputs(batch, prior)
    require(
        doc(batch / "roi-boundaries.json")
        == dict(
            begin_visit=199, end_visit=206, frame=2, first_mb=0, next_mb=7
        ),
        "Unexpected observer boundaries",
    )
    for key in ("sw", "immediate"):
        elf = prior / "guest" / f"{key}.elf"
        require(
            symbols(elf, key) == doc(prior / key / "markers.json"),
            "Reference ELF markers differ",
        )
        require(
            doc(prior / key / "command.json")[-3:] == [str(elf), *INPUT_ARGS],
            "Reference guest or argv differs",
        )
    write_json(
        batch / "sources.json",
        dict(
            prior=str(prior), application=str(app), reference_args=INPUT_ARGS
        ),
    )
    print(
        f"Verified QEMU pixels, slice bits and {len(calls)} calls in seven macroblocks",
        flush=True,
    )


def launch(batch, prior, app, mode):
    case = batch / mode
    work = case / "work"
    kind = "sw" if mode == "sw" else "immediate"
    elf = prior / "guest" / f"{kind}.elf"
    sim = batch / "model/build/RISCV_DASICS/gem5.opt"
    cfg = batch / "observe/config.py"
    budget = -1 if mode == "sw" else MODES[mode]
    require(
        (batch / "observe/observer.so").is_file(),
        "Build the retirement observer first",
    )
    case.mkdir()
    prepare_workdir(app, "test", work, None)
    cmd = [
        str(sim),
        "--listener-mode=off",
        f"--outdir={case / 'm5out'}",
        str(cfg),
        "--workdir",
        str(work),
        "--stdout",
        str(work / "stdout"),
        "--stderr",
        str(work / "stderr"),
        str(elf),
        *INPUT_ARGS,
    ]
    write_json(case / "markers.json", symbols(elf, kind))
    write_json(case / "command.json", cmd)
    env = os.environ | dict(
        LC_ALL="C",
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        HELDOUT_CASE=str(case),
        GEM5_REPO_DIR=str(REPO),
        DASICS_BUDGET=str(budget),
        DASICS_BUDGET_EVENTS=str(case / "budget-events.csv"),
    )
    started = timestamp()
    (case / "started_at").write_text(started + "\n")
    print(f"{started} START {mode}", flush=True)
    rc = 1
    try:
        with (case / "gem5.log").open("w") as log:
            rc = subprocess.run(
                cmd, cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT
            ).returncode
        require(rc == 0, f"{mode} gem5 exited with {rc}")
    finally:
        finished = timestamp()
        (case / "finished_at").write_text(finished + "\n")
        (case / "exit-code").write_text(f"{rc}\n")
        print(f"{finished} END {mode} ({rc})", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "run", "baselines"))
    parser.add_argument("modes", nargs="*", metavar="MODE")
    parser.add_argument("--batch", type=Path, required=True)
    parser.add_argument(
        "--reference", type=Path, default=os.getenv("DASICS_HELDOUT_BATCH")
    )
    args = parser.parse_args()
    if not args.reference:
        parser.error("set DASICS_HELDOUT_BATCH or pass --reference")
    if len(set(args.modes)) != len(args.modes) or any(
        key not in MODES for key in args.modes
    ):
        parser.error("choose distinct modes from " + ", ".join(MODES))
    batch, prior = args.batch.resolve(), args.reference.resolve()
    app = Path(os.getenv("V5_SPEC_ROOT", SPEC)).resolve() / "riscv-h264ref"
    if args.action == "prepare":
        prepare(batch, prior, app)
    elif args.action == "baselines":
        subprocess.run(
            [
                sys.executable,
                str(HERE.parent / "analysis/verify.py"),
                "--batch",
                str(batch),
                "--reference",
                str(prior),
                "--baselines",
            ],
            check=True,
        )
    else:
        modes = args.modes or list(MODES)
        with ThreadPoolExecutor(max_workers=len(modes)) as pool:
            futures = [
                pool.submit(launch, batch, prior, app, mode) for mode in modes
            ]
            for future in futures:
                future.result()


if __name__ == "__main__":
    main()
