# SPDX-License-Identifier: BSD-3-Clause
"""Run the all-immediate control and four one-instruction interventions per function."""

import argparse
import filecmp
import json
import os
import subprocess
import sys
from concurrent.futures import (
    ThreadPoolExecutor,
    as_completed,
)
from pathlib import Path

from prepare_targets import (
    SPEC,
    rows,
    targets,
)

HERE = Path(__file__).resolve().parent
REPO = next(
    p for p in HERE.parents if (p / "configs/spec/spec_platform.py").is_file()
)
sys.path.insert(0, str(REPO / "tests/test-progs/spec"))
from run import prepare_workdir


def verify_control(case, reference):
    for filename in (
        "windows.csv",
        "m5out/retire.log",
        "m5out/prefix-events.csv",
        "m5out/borrower-retire.csv",
        "wait.csv",
    ):
        if not filecmp.cmp(
            case / filename, reference / filename, shallow=False
        ):
            raise ValueError(f"{case}: observation changed {filename}")
    actual = json.loads((case / "result.json").read_text())
    expected = json.loads((reference / "result.json").read_text())
    for key in (
        "calls",
        "first_gate_tick",
        "guest_exit_tick",
        "gate_sum_cycles",
        "gate_to_exit_cycles",
        "sim_insts",
        "save_retired",
        "load_retired",
    ):
        if actual[key] != expected[key]:
            raise ValueError(f"{case}: control mismatch for {key}")


def run_case(batch, reference, app, group, mode, selected, analyze_only):
    pc, _, filename, calls = SPEC[group]
    case = batch / group / mode
    work = case / "work"
    if analyze_only:
        if not (case / "m5out/stats.txt").is_file():
            raise FileNotFoundError(f"{case}: missing completed simulation")
    else:
        case.mkdir(parents=True, exist_ok=False)
        prepare_workdir(app, "test", work, None)
    prior = reference / group
    command = json.loads((prior / "0/command.json").read_text())
    elf = prior / "guest/hw.elf"
    result = prior / "ref/work" / filename
    argv = json.loads((app / "workload.json").read_text())["sizes"]["test"][
        "runs"
    ][0]["argv"]
    if (
        argv != ["-d", "foreman_test_encoder_baseline.cfg"]
        or command[-2:] != argv
    ):
        raise ValueError(
            "Fixed-zero reference must use the official Foreman input"
        )
    markers = dict(
        value.split("=", 1)
        for flag, value in zip(command, command[1:])
        if flag == "--retired-pc"
    )
    args = [
        sys.executable,
        "-B",
        HERE.parent / "real_functions/common/run.py",
        "--policy",
        "0",
        "--case",
        case,
        "--work",
        work,
        "--elf",
        elf,
        "--calls",
        str(calls),
        "--check-file",
        f"{filename}={result}",
    ]
    for marker in ("start", "end", "body"):
        args.extend(("--" + marker, markers.pop(marker)))
    for marker, value in markers.items():
        args.extend(("--mark", f"{marker}={value}"))
    if analyze_only:
        args.append("--analyze-only")
    args.extend(("--", *argv))
    controls = dict(
        MAINSORT_ADAPTIVE_POLICY="0",
        DASICS_TARGET_PC=pc,
        DASICS_TARGET_SNS=",".join(r["owner_sn"] for r in selected),
        DASICS_WAIT_SN="0" if mode == "immediate" else selected[0]["owner_sn"],
        DASICS_TARGET_LOG=str(case / "target.csv"),
    )
    # The common runner reads the private simulator and observer from this directory.
    # Keep its working tree and the parent observation build separate.
    env = os.environ | controls | {"DASICS_ADAPTIVE_BATCH": str(batch)}
    if not analyze_only:
        (case / "environment.json").write_text(
            json.dumps(controls, indent=2) + "\n"
        )
    with (case / "validation.log").open("w") as log:
        subprocess.run(
            args, env=env, stdout=log, stderr=subprocess.STDOUT, check=True
        )
    if mode == "immediate":
        verify_control(case, prior / "0")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--analyze-only", action="store_true")
    args = parser.parse_args()
    batch, reference = args.batch.resolve(), args.reference.resolve()
    manifest = rows(batch / "targets.csv")
    expected = [r for group in SPEC for r in targets(reference, group)]
    if manifest != [{k: str(v) for k, v in r.items()} for r in expected]:
        raise ValueError(
            "Target manifest differs from the retiring immediate borrowers"
        )
    app = (
        Path(
            os.environ.get("V5_SPEC_ROOT", REPO / "tests/test-progs/spec")
        ).resolve()
        / "riscv-h264ref"
    )
    jobs = []
    for group in SPEC:
        group_targets = [r for r in manifest if r["workload"] == group]
        jobs.append((group, "immediate", group_targets))
        jobs.extend((group, "wait-" + r["call"], [r]) for r in group_targets)
    if not args.analyze_only and any(
        (batch / g / m).exists() for g, m, _ in jobs
    ):
        raise FileExistsError("Use a fresh batch directory or --analyze-only")
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        by_future = {
            pool.submit(
                run_case, batch, reference, app, g, m, rs, args.analyze_only
            ): (g, m)
            for g, m, rs in jobs
        }
        for f in as_completed(by_future):
            g, m = by_future[f]
            case = batch / g / m
            try:
                f.result()
            except Exception:
                if case.is_dir():
                    (case / "job.exit").write_text("1\n")
                raise
            (case / "job.exit").write_text("0\n")
            print(f"PASS {g}/{m}", flush=True)


if __name__ == "__main__":
    main()
