# SPDX-License-Identifier: BSD-3-Clause
"""Measure and pair the five tokenizer call sites in SoPlex test.mps."""

import argparse
import csv
import filecmp
import gzip
import json
import os
import sys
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
CASE = REPO / "tests/test-progs/spec/riscv-soplex"
sys.path.insert(0, str(CASE / "protected"))
import run_perf
from perf_compare import (
    CYCLES,
    load,
)
from perf_sites import discover_pair


def run(policy, verify_only):
    reference = Path(os.environ["DASICS_V5_BATCH"]).resolve() / "spec-a"
    elfs = reference / "elfs/soplex"
    sw, hw = (elfs / f"soplex-perf-{v}.elf" for v in ("sw", "hw"))
    mode = "sw" if policy == "sw" else "hw"
    elf = sw if mode == "sw" else hw
    markers, sites = discover_pair(sw, hw)
    out = BATCH / "strtok" / policy
    m5 = out / mode / "m5out"
    if not verify_only:
        out.mkdir(parents=True)
        (out / "m5out").symlink_to(
            Path(mode) / "m5out", target_is_directory=True
        )
        os.environ.update(
            MAINSORT_BORROW_POLICY="off" if policy == "sw" else policy,
            DASICS_BORROW_WAIT_LOG=str(out / "wait.csv"),
        )
        original = run_perf.gem5_command

        def command(*args, **kwargs):
            cmd = original(*args, **kwargs)
            cmd[cmd.index(str(REPO / "build/RISCV_DASICS/gem5.opt"))] = str(
                BATCH / "delay-source/build/RISCV_DASICS/gem5.opt"
            )
            cmd[
                cmd.index(
                    str(REPO / "configs/spec/riscv_se_dasics_v5_full.py")
                )
            ] = str(BATCH / "config.py")
            return cmd

        run_perf.gem5_command = command
        try:
            ordinary = (
                Path(os.environ.get("V5_SPEC_ROOT", CASE.parent)) / CASE.name
            )
            run_perf.run_one(
                mode,
                elf,
                ordinary,
                out,
                read_json(CASE / "workload.json")["sizes"]["test"],
                markers,
                sites,
            )
        finally:
            run_perf.gem5_command = original
    lo, hi = verify_core(m5, elf, policy)
    expected = (
        reference
        / "soplex"
        / {"sw": "new-sw", "off": "new-off"}.get(policy, "new-on")
    )
    windows, stats, period = load(out, markers, sites, mode)
    require(
        period == 500 and len(windows) == 9596,
        "Invalid clock period or gate count",
    )
    with (
        gzip.open(expected / "windows.csv.gz", "rt") as ref,
        gzip.open(out / "windows.csv.gz", "wt", newline="") as f,
    ):
        writer = csv.writer(f)
        writer.writerow(
            (
                "call_pc",
                "occurrence",
                "category",
                "start_tick",
                "end_tick",
                "cycles",
            )
        )
        for w, r in zip(windows, csv.DictReader(ref), strict=True):
            require(
                (w.call, w.occurrence, w.category)
                == (
                    int(r["call_pc"], 16),
                    int(r["occurrence"]),
                    r["category"],
                ),
                "Token call identity changed",
            )
            if policy in ("0", "off", "sw"):
                require(
                    (w.tick, w.resume_tick)
                    == (int(r["start_tick"]), int(r["end_tick"])),
                    "Control window timestamps differ",
                )
            writer.writerow(
                (
                    hex(w.call),
                    w.occurrence,
                    w.category,
                    w.tick,
                    w.resume_tick,
                    w.cycles,
                )
            )
    guest = read_json(out / mode / "result.json")
    require(
        guest["status"] == "PASS"
        and {d["file"]: d["status"] for d in guest["comparisons"]}
        == {"test.out": "PASS", "test.stderr": "PASS"},
        "SoPlex output comparison failed",
    )
    end = exit_tick(out / mode / "work/01/gem5.log")
    require(
        (end - windows[0].tick) % period == 0,
        "Nonintegral gate-to-exit interval",
    )
    prefix, owners = loan_events(m5, policy, end)
    if policy in ("0", "off", "sw"):
        require(
            stats[CYCLES]
            == read_json(expected / "case-summary.json")["whole_cycles"],
            "Control whole cycles differ",
        )
    if policy == "0":
        # This reference retains only prefixes. A retired borrower must match
        # a retired SAVE even when there is no reference borrower CSV.
        require(
            filecmp.cmp(
                m5 / "prefix-events.csv",
                expected / mode / "m5out/prefix-events.csv",
                shallow=False,
            ),
            "Reference prefix events differ",
        )
    result = dict(
        workload="strtok",
        policy=policy,
        status="PASS",
        calls=len(windows),
        gate_sum_cycles=sum(w.cycles for w in windows),
        gate_to_exit_cycles=(end - windows[0].tick) // period,
        whole_cycles=stats[CYCLES],
        first_gate_tick=windows[0].tick,
        exit_tick=end,
        comparisons=["test.out", "test.stderr"],
        body_borrowers=sum(lo <= int(r["pc"], 0) < hi for r in owners),
        **prefix,
    )
    (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("policy", choices=POLICIES)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    run(args.policy, args.verify_only)
