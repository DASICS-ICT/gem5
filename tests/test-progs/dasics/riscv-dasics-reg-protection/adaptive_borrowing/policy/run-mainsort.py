# SPDX-License-Identifier: BSD-3-Clause
"""Run the instrumented mainSort and compare its outputs with the fixed controls."""

import argparse
import configparser
import filecmp
import json
import os
import re
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
repo = next(
    p for p in here.parents if (p / "configs/spec/spec_platform.py").is_file()
)
suite = repo / "tests/test-progs/dasics/riscv-dasics-reg-protection"
sys.path.insert(0, str(suite / "borrow_delay_sweep"))
from function_trace import (
    exit_tick,
    loan_events,
    read_json,
    require,
    verify_core,
)

BUFFERS = ("block.bin", "quadrant.bin", "ptr.bin", "budget.bin", "ftab.bin")
DATASETS = {"program": ("input.program", "5"), "dryer": ("dryer.jpg", "2")}


def retired_markers(path):
    expr = re.compile(r"^\s*(\d+): .*?retired pc=(0x[0-9a-f]+)\b")
    with path.open() as f:
        for line in f:
            match = expr.match(line)
            if match:
                yield int(match[1]), int(match[2], 16)


def stat(path, key):
    rows = re.findall(
        "^" + re.escape(key) + r"\s+(\d+)\b", path.read_text(), re.M
    )
    require(len(rows) == 1, f"Missing or ambiguous statistic {key} in {path}")
    return int(rows[0])


def control_markers(case):
    cmd = read_json(case / "command.json")
    return dict(
        cmd[i + 1].split("=", 1)
        for i, arg in enumerate(cmd)
        if arg == "--retired-pc"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=DATASETS)
    parser.add_argument("policy", choices=["0", "1", "adaptive"])
    parser.add_argument("--batch", type=Path, default=here)
    parser.add_argument("--verify-only", action="store_true")
    a = parser.parse_args()
    batch = a.batch.resolve()
    case = batch / a.dataset / a.policy
    work, out = case / "work", case / "m5out"
    sort = Path(os.environ["DASICS_REAL_BATCH"]).resolve() / "bzip-main-sort"
    control = (
        Path(os.environ["DASICS_DELAY_BATCH"]).resolve()
        / a.dataset
        / ("0" if a.policy == "adaptive" else a.policy)
    )
    original = sort if a.dataset == "program" else sort / "dryer"
    elf = sort / "build/hw.elf"
    markers = control_markers(control)
    if not a.verify_only:
        case.mkdir(parents=True, exist_ok=False)
        work.mkdir()
        filename, size = DATASETS[a.dataset]
        (work / filename).symlink_to(
            (original / "runs/on/work" / filename).resolve(strict=True)
        )
        cmd = [
            str(batch / "adaptive-source/build/RISCV_DASICS/gem5.opt"),
            "--listener-mode=off",
            f"--outdir={out}",
            "--debug-flags=PcCountTracker",
            "--debug-file=retire.log",
            str(batch / "config.py"),
            "--workdir",
            str(work),
            "--stdout",
            str(work / "stdout"),
            "--stderr",
            str(work / "stderr"),
        ]
        for name, pc in markers.items():
            cmd.extend(["--retired-pc", f"{name}={pc}"])
        cmd.extend([str(elf), filename, size])
        env = os.environ | dict(
            MAINSORT_ADAPTIVE_POLICY=a.policy,
            DASICS_BORROW_WAIT_LOG=str(case / "wait.csv"),
            DASICS_ADAPTIVE_LOG=str(case / "adaptive.csv"),
        )
        (case / "command.json").write_text(json.dumps(cmd, indent=2) + "\n")
        with (case / "gem5.log").open("w") as log:
            subprocess.run(
                cmd,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=5400,
            )

    baseline = read_json(control / "result.json")
    stop = exit_tick(case / "gem5.log")
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(out / "config.ini")
    require(
        cfg["system.cpu"].getboolean("dasicsAdaptiveIntBorrow")
        == (a.policy == "adaptive"),
        "Wrong adaptive policy",
    )
    lo, hi = verify_core(out, elf, "0" if a.policy == "adaptive" else a.policy)
    for name in BUFFERS:
        require(
            filecmp.cmp(
                work / name, original / "capture/after" / name, shallow=False
            ),
            f"QEMU output differs: {name}",
        )
    require(
        filecmp.cmp(work / "stdout", control / "work/stdout", shallow=False),
        "Guest stdout differs",
    )
    counts = read_json(out / "retired-pcs.json")
    require(
        counts == read_json(control / "m5out/retired-pcs.json"),
        "Marker counts differ",
    )
    require(
        all(
            counts[k] == 1
            for k in (
                "sort_gate",
                "gate_call",
                "b_main_sort",
                "gate_return",
                "gate_ret",
            )
        )
        and counts["sort_assert_fail"] == 0,
        "Expected one complete mainSort call",
    )
    pc_names = {int(pc, 0): name for name, pc in markers.items()}
    stamps = {}
    for tick, pc in retired_markers(out / "retire.log"):
        stamps[pc_names[pc]] = tick
    gate, ret = stamps["sort_gate"], stamps["gate_ret"]
    require(
        gate
        == read_json(original / "runs/on/raw-summary.json")["stats"][
            "sort_gate"
        ],
        "Execution before gate entry changed",
    )
    require(
        gate <= ret <= stop
        and (ret - gate) % 500 == 0
        and (stop - ret) % 500 == 0,
        "Invalid gate timing",
    )
    for key in ("simInsts", "system.cpu.commitStats0.numInsts"):
        require(
            stat(out / "stats.txt", key)
            == stat(control / "m5out/stats.txt", key),
            f"Different {key}",
        )
    info, owners = loan_events(out, a.policy, stop)
    summary = dict(
        dataset=a.dataset,
        policy=a.policy,
        status="PASS",
        gate_to_exit_cycles=(stop - gate) // 500,
        gate_cycles=(ret - gate) // 500,
        post_return_cycles=(stop - ret) // 500,
        whole_program_cycles=stat(out / "stats.txt", "system.cpu.numCycles"),
        **info,
        body_borrowers=sum(lo <= int(r["pc"], 0) < hi for r in owners),
        qemu_bytes=sum((work / k).stat().st_size for k in BUFFERS),
        hot_retire=counts["original_reject_instruction"],
    )
    if a.policy != "adaptive":
        require(
            summary == baseline,
            "Fixed-policy metrics differ from the delay sweep",
        )
        require(
            list(retired_markers(out / "retire.log"))
            == list(retired_markers(control / "m5out/retire.log")),
            "Fixed-policy marker timestamps differ",
        )
        for file in (
            "m5out/prefix-events.csv",
            "m5out/borrower-retire.csv",
            "wait.csv",
        ):
            require(
                filecmp.cmp(case / file, control / file, shallow=False),
                f"Fixed-policy trace differs: {file}",
            )
    if a.verify_only:
        require(
            summary == read_json(case / "result.json"),
            "Replayed summary differs",
        )
    else:
        (case / "result.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))


if __name__ == "__main__":
    main()
