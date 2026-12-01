# SPDX-License-Identifier: BSD-3-Clause
"""Trace integer register pressure in the existing SoPlex strtok hardware gate."""

import argparse
import configparser
import csv
import json
from pathlib import Path

from elftools.elf.elffile import ELFFile
from perf_compare import (
    EXPECTED,
    probe_targets,
)
from perf_sites import discover_pair
from run_pair import (
    CASE,
    gem5_command,
    guest_exit_ok,
    spec,
    spec_outputs,
)
from run_perf import check_counts


def read_json(path):
    return json.loads(path.read_text())


def model_config(path):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.optionxform = str
    with path.open() as src:
        cfg.read_file(src)
    # Only the directory and its stdout/stderr destinations change on replay.
    for key in ("cwd", "output", "errout"):
        del cfg["system.cpu.workload"][key]
    return cfg


def capture(ordinary, paired, batch):
    archive = paired / "hw"
    saved = read_json(archive / "result.json")
    if (
        saved["status"] != "PASS"
        or read_json(paired / "summary.json")["status"] != "PASS"
    ):
        raise ValueError("Expected a passing paired test.mps run")
    elf_dir = paired / "elfs"
    elf = elf_dir / "soplex-perf-hw.elf"
    markers, sites = discover_pair(elf_dir / "soplex-perf-sw.elf", elf)
    targets = probe_targets(markers, sites, "hw")
    if targets != saved["targets"]:
        raise ValueError("The gate and archived probe addresses disagree")
    with (paired / "paired-calls.csv").open(newline="") as src:
        rows = list(csv.DictReader(src))
    if len(rows) != sum(EXPECTED.values()):
        raise ValueError("Incomplete paired call table")
    # Keep the complete infrequently repeated string-processing interval.
    # The margins cover speculative Rename and delayed commit feedback.
    margin = 100_000_000
    start = max(0, int(rows[0]["hw_call_tick"]) - margin)
    end = int(rows[-1]["hw_resume_tick"]) + margin
    plan = read_json(CASE / "workload.json")["sizes"]["test"]
    (invocation,) = plan["runs"]
    spec.require_executable(
        ordinary.parent / "tools/specdiff-runtime/bin/specdiff"
    )
    for item in plan["comparisons"]:
        spec.reference_file(ordinary, "test", item["file"])
    current, m5out = batch / "work/01", batch / "m5out"
    if current.exists() or m5out.exists():
        raise ValueError("Use a fresh batch directory")
    batch.mkdir(parents=True, exist_ok=True)
    before = spec.prepare_workdir(ordinary, "test", current, None)
    command = gem5_command(elf, targets, m5out, current, invocation)
    index = command.index("--listener-mode=off")
    trace = m5out / "full-trace.log"
    command[index:index] = [
        "--debug-flags=O3RegPressure",
        f"--debug-start={start}",
        f"--debug-end={end}",
        f"--debug-file={trace.name}",
    ]
    result = dict(
        status="FAIL",
        targets=targets,
        command=command,
        trace_start=start,
        trace_end=end,
    )
    try:
        rc = spec.execute(command, current, invocation, "gem5")
        result["returncode"] = rc
        if not guest_exit_ok(current, rc):
            raise ValueError(f"Guest exit failed; see {current}/gem5.log")
        result["guest_exit_code"] = 0
        checks = spec_outputs(ordinary, current, plan, before, rc)
        result["comparisons"] = checks
        if {v["file"]: v["status"] for v in checks} != {
            "test.out": "PASS",
            "test.stderr": "PASS",
        }:
            raise ValueError("SPEC output comparison failed")
        counts = read_json(m5out / "retired-pcs.json")
        check_counts(counts, targets, sites)
        if counts != saved["retired_pcs"]:
            raise ValueError("Retirement totals differ from the archived run")
        result["retired_pcs"] = counts
        if model_config(archive / "m5out/config.ini") != model_config(
            m5out / "config.ini"
        ):
            raise ValueError(
                "CPU or workload configuration differs from the archived hardware run"
            )
        for stat in (
            "system.cpu.numCycles",
            "system.cpu.commitStats0.numInsts",
        ):
            value = spec.last_stat(m5out, stat)
            if value is None or value != spec.last_stat(
                archive / "m5out", stat
            ):
                raise ValueError(
                    f"Archived and current totals differ for {stat}"
                )
            result[stat] = value
        spec.require_file(trace)
        if not trace.stat().st_size:
            raise ValueError("Empty PRF trace")
        result["status"] = "PASS"
        print(
            f"PASS: {counts['b_strtok']:,} calls, outputs and complete-program statistics matched",
            flush=True,
        )
    except (OSError, ValueError, KeyError) as exc:
        result["error"] = str(exc)
        raise
    finally:
        spec.write_result(batch / "capture.json", result)
    return trace


def summarize(paired, batch):
    from compact_pressure import compact
    from strtok_pressure_events import analyze_events
    from strtok_pressure_summary import save_summary

    record = read_json(batch / "capture.json")
    if record["status"] != "PASS":
        raise ValueError("Expected a passing hardware capture")
    elf = paired / "elfs/soplex-perf-hw.elf"
    markers, sites = discover_pair(paired / "elfs/soplex-perf-sw.elf", elf)
    if record["targets"] != probe_targets(markers, sites, "hw"):
        raise ValueError(
            "Pressure capture and current ELF probe addresses differ"
        )
    with elf.open("rb") as stream:
        table = ELFFile(stream).get_section_by_name(".symtab")
        start, end = (
            table.get_symbol_by_name(f"__dasics_untrusted_{name}")[0][
                "st_value"
            ]
            for name in ("start", "end")
        )
    if start >= end or start != markers["b_strtok"]:
        raise ValueError("Unexpected B code range")
    raw = batch / "m5out/full-trace.log"
    trace = batch / "m5out/pressure.log.gz"
    if not raw.exists() and not trace.exists():
        raw = raw.with_suffix(".log.gz")
    if raw.is_file():
        counts = compact(raw, trace, markers, sites, start, end)
        spec.write_result(batch / "trace-filter.json", counts)
    elif not trace.is_file():
        raise FileNotFoundError(f"No raw or compact pressure trace in {batch}")
    diagnostics = {}
    rows = analyze_events(
        trace,
        paired / "paired-calls.csv",
        markers,
        sites,
        start,
        end,
        diagnostics=diagnostics,
    )
    result = save_summary(rows, batch)
    spec.write_result(batch / "replay-diagnostics.json", diagnostics)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ordinary-case", type=Path, required=True)
    parser.add_argument("--paired-batch", type=Path, required=True)
    parser.add_argument("--batch", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--capture-only",
        action="store_true",
        help="Run and validate the hardware trace",
    )
    mode.add_argument(
        "--replay",
        action="store_true",
        help="Analyze a previously captured hardware trace",
    )
    args = parser.parse_args()
    batch, paired = args.batch.resolve(), args.paired_batch.resolve()
    if not args.replay:
        capture(args.ordinary_case.resolve(), paired, batch)
    if not args.capture_only:
        summarize(paired, batch)
