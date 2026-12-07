# SPDX-License-Identifier: BSD-3-Clause
"""Time Foreman calls while validating their guest output and retirement against the reference."""

import argparse
import csv
import filecmp
import json
import os
import re
import subprocess
import sys
from bisect import bisect_right
from pathlib import Path

from function_trace import (
    POLICIES,
    exit_tick,
    loan_events,
    read_json,
    require,
    verify_core,
)

BATCH = Path(__file__).resolve().parent
REPO = next(
    p for p in BATCH.parents if (p / "configs/spec/spec_platform.py").is_file()
)
sys.path.insert(0, str(REPO / "tests/test-progs/spec"))
import run as spec


def stat(directory, key):
    matches = re.findall(
        "^" + re.escape(key) + r"\s+(\d+)\b",
        (directory / "stats.txt").read_text(),
        re.M,
    )
    require(len(matches) == 1, f"Missing or duplicated {key}")
    return int(matches[0])


def marks(directory):
    pattern = re.compile(r"^\s*(\d+):.*?retired pc=(0x[0-9a-f]+)")
    with (directory / "retire.log").open() as stream:
        return [
            (int(m[1]), int(m[2], 16))
            for line in stream
            if (m := pattern.match(line))
        ]


def run(name, policy, verify_only):
    prev = Path(os.environ["DASICS_REAL_BATCH"]).resolve() / f"h264-{name}"
    old = prev / (policy if policy in ("sw", "off") else "on")
    case = BATCH / name / policy
    work, m5 = case / "work", case / "m5out"
    elf = prev / "guest" / ("sw.elf" if policy == "sw" else "hw.elf")
    if not verify_only:
        case.mkdir(parents=True)
        ordinary = (
            Path(
                os.environ.get("V5_SPEC_ROOT", REPO / "tests/test-progs/spec")
            )
            / "riscv-h264ref"
        )
        spec.prepare_workdir(ordinary, "test", work, None)
        # Marker names and PCs were discovered for this reference ELF. Rebuild
        # all host paths so a relocated reference never uses a stale binary.
        previous = read_json(old / "command.json")
        cmd = [
            str(BATCH / "delay-source/build/RISCV_DASICS/gem5.opt"),
            "--listener-mode=off",
            f"--outdir={m5}",
            "--debug-flags=PcCountTracker",
            "--debug-file=retire.log",
            str(BATCH / "config.py"),
            "--workdir",
            str(work),
            "--stdout",
            str(work / "out"),
            "--stderr",
            str(work / "err"),
        ]
        for i, opt in enumerate(previous):
            if opt == "--retired-pc":
                cmd.extend((opt, previous[i + 1]))
        (invocation,) = read_json(ordinary / "workload.json")["sizes"]["test"][
            "runs"
        ]
        cmd += [str(elf), *invocation["argv"]]
        env = os.environ | {
            "MAINSORT_BORROW_POLICY": "off" if policy == "sw" else policy,
            "DASICS_BORROW_WAIT_LOG": str(case / "wait.csv"),
        }
        (case / "command.json").write_text(json.dumps(cmd, indent=2) + "\n")
        with (case / "gem5.log").open("w") as log:
            subprocess.run(
                cmd,
                cwd=work,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
                timeout=3600,
                check=True,
            )
    end = exit_tick(case / "gem5.log")
    lo, hi = verify_core(m5, elf, policy)
    digest = f"protected-{name}-checks.csv"
    require(
        filecmp.cmp(work / digest, prev / "ref/work" / digest, shallow=False),
        "QEMU caller digest differs",
    )
    ref = old / "m5out"
    require(
        read_json(m5 / "retired-pcs.json")
        == read_json(ref / "retired-pcs.json")
        and stat(m5, "simInsts") == stat(ref, "simInsts"),
        "Retired code coverage changed",
    )
    events, baseline = marks(m5), marks(ref)
    require(
        events
        and [p for _, p in events] == [p for _, p in baseline]
        and events[0] == baseline[0],
        "Guest marker order or initial timing changed",
    )
    if policy in ("0", "off", "sw"):
        require(
            events == baseline
            and stat(m5, "system.cpu.numCycles")
            == stat(ref, "system.cpu.numCycles"),
            "Control run timing differs from reference",
        )
        for f in ("prefix-events.csv", "borrower-retire.csv"):
            require(
                filecmp.cmp(m5 / f, ref / f, shallow=False),
                f"Control evidence differs: {f}",
            )
    cmd = read_json(case / "command.json")
    points = {
        v.split("=")[0]: int(v.split("=")[1], 16)
        for i, v in enumerate(cmd)
        if i and cmd[i - 1] == "--retired-pc"
    }
    windows = []
    start = None
    for tick, pc in events:
        if pc == points["start"]:
            require(start is None, "Nested window")
            start = tick
        elif pc == points["end"]:
            require(
                start is not None
                and tick >= start
                and (tick - start) % 500 == 0,
                "Incomplete window",
            )
            windows.append((start, tick, (tick - start) // 500))
            start = None
    count = 256 if name == "dct" else 1
    require(
        start is None
        and len(windows) == count
        and len((work / digest).read_text().splitlines()) == count,
        "Call count mismatch",
    )
    with (case / "windows.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("occurrence", "start_tick", "end_tick", "cycles"))
        writer.writerows((i, *w) for i, w in enumerate(windows, 1))
    prefix, owners = loan_events(m5, policy, end)
    starts = [v[0] for v in windows]
    affected = set()
    body = 0
    for owner in owners:
        if lo <= int(owner["pc"], 16) < hi:
            tick = int(owner["tick"])
            i = bisect_right(starts, tick) - 1
            require(
                i >= 0 and tick <= windows[i][1],
                "Borrower outside gate window",
            )
            body += 1
            affected.add(i)
    require((end - starts[0]) % 500 == 0, "Nonintegral phase")
    result = dict(
        workload=name,
        policy=policy,
        status="PASS",
        calls=count,
        gate_sum_cycles=sum(v[2] for v in windows),
        gate_to_exit_cycles=(end - starts[0]) // 500,
        whole_cycles=stat(m5, "system.cpu.numCycles"),
        body_borrowers=body,
        checked_calls=count,
        first_gate_tick=starts[0],
        guest_exit_tick=end,
        affected_calls=len(affected),
        **prefix,
    )
    if policy in ("0", "off", "sw"):
        require(
            result["gate_sum_cycles"] == read_json(old / "result.json")["sum"],
            "Control gate window differs",
        )
    (case / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=("dct", "dist"))
    parser.add_argument("policy", choices=POLICIES)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    run(args.name, args.policy, args.verify_only)
