#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Validate and time one SoPlex strtok gate on a fixed linked workload."""

import argparse
import configparser
import csv
import gzip
import json
import os
import sys
from pathlib import Path

from elftools.elf.elffile import ELFFile

BATCH = Path(__file__).resolve().parent
REPO = next(
    p for p in BATCH.parents if (p / "configs/spec/spec_platform.py").is_file()
)
CASE = REPO / "tests/test-progs/spec/riscv-soplex"
ORDINARY = (
    Path(os.environ.get("V5_SPEC_ROOT", CASE.parent)).resolve() / CASE.name
)
ELFS = BATCH / "spec-a/elfs/soplex"
REFERENCE = Path(
    os.environ.get(
        "V5_SOPLEX_TOKEN_REFERENCE",
        BATCH / "references/soplex/test/hw/work/01/strtok-tokens.csv",
    )
)
STANDARD_CONFIG = REPO / "configs/spec/riscv_se_dasics_v5_full.py"
STANDARD_BIN = REPO / "build/RISCV_DASICS/gem5.opt"

sys.path.insert(0, str(CASE / "protected"))
import run_pair
import run_perf
from perf_compare import (
    CYCLES,
    load,
)
from perf_sites import discover_pair


def verify_frame(path):
    with path.open("rb") as stream:
        table = ELFFile(stream).get_section_by_name(".symtab")
        size = table.get_symbol_by_name("__dasics_context_size")
        if not size or len(size) != 1 or size[0]["st_value"] != 512:
            raise ValueError(f"Unexpected context size in {path}")


def verify_config(directory, elf, label):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(directory / "config.ini")
    cpu = cfg["system.cpu"]
    if [
        cpu.getint(k)
        for k in ("numROBEntries", "numPhysIntRegs", "numPhysFloatRegs")
    ] != [96, 128, 160]:
        raise ValueError(f"{directory}: CPU capacities differ from v5_full")
    if label.startswith("new-") and cpu.getboolean("dasicsSaveProbe") != (
        label == "new-on"
    ):
        raise ValueError(f"{directory}: incorrect borrow policy")
    if label == "new-on" and cpu.getint("dasicsNumBorrowCandidates") != 31:
        raise ValueError(f"{directory}: incomplete candidate set")
    if not Path(cfg["system.cpu.workload"]["executable"]).samefile(elf):
        raise ValueError(f"{directory}: incorrect ELF")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "label", choices=("new-sw", "new-off", "new-on", "old-sw", "old-hw")
    )
    label = parser.parse_args().label
    mode = "sw" if label.endswith("-sw") else "hw"
    out = BATCH / "spec-a/soplex" / label
    short = ELFS / f"soplex-{mode}.elf"
    perf = ELFS / f"soplex-perf-{mode}.elf"
    elf_sw, elf_hw = (ELFS / f"soplex-perf-{v}.elf" for v in ("sw", "hw"))
    for elf in (short, elf_sw, elf_hw):
        verify_frame(elf)
    markers, sites = discover_pair(elf_sw, elf_hw)
    plan = json.loads((CASE / "workload.json").read_text())["sizes"]["test"]
    reference = run_pair.read_trace(REFERENCE)
    if len(reference) != 9596:
        raise ValueError("Functional reference count differs")
    actual_execute = run_pair.spec.execute

    def execute(command, workdir, invocation, stage):
        if label.startswith("old-"):
            command[command.index(str(STANDARD_BIN))] = str(
                BATCH / "old-gem5.opt"
            )
        elif label == "new-on":
            command[command.index(str(STANDARD_CONFIG))] = str(
                BATCH / "borrow_config.py"
            )
        return actual_execute(command, workdir, invocation, stage)

    run_pair.spec.execute = execute
    pcs = run_pair.marker_pcs(short, mode)
    _, short_counts = run_pair.run_one(
        "short", mode, short, pcs, ORDINARY, out, plan
    )
    verify_config(out / "short" / mode / "m5out", short, label)
    run_perf.run_one(mode, perf, ORDINARY, out, plan, markers, sites)
    verify_config(out / mode / "m5out", perf, label)
    windows, stats, period = load(out, markers, sites, mode)
    if period != 500:
        raise ValueError(f"Unexpected clock period {period}")
    with gzip.open(out / "windows.csv.gz", "wt", newline="") as dest:
        writer = csv.writer(dest)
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
        for row, (kind, offset, _) in zip(windows, reference, strict=True):
            category = kind + ("_null" if offset == -1 else "_token")
            if row.category != category:
                raise ValueError(
                    f"{label}: token category disagrees with oracle"
                )
            writer.writerow(
                (
                    hex(row.call),
                    row.occurrence,
                    row.category,
                    row.tick,
                    row.resume_tick,
                    row.cycles,
                )
            )
    result = dict(
        calls=len(windows),
        window_cycles=sum(row.cycles for row in windows),
        whole_cycles=stats[CYCLES],
        instructions=stats["system.cpu.commitStats0.numInsts"],
        loads=stats["system.cpu.commitStats0.numLoadInsts"],
        stores=stats["system.cpu.commitStats0.numStoreInsts"],
        scenario=label,
        guest_elf=str(perf),
        cpu_ticks_per_cycle=period,
        short_counts=short_counts,
        specdiff=["test.out", "test.stderr"],
    )
    (out / "case-summary.json").write_text(json.dumps(result, indent=2) + "\n")
    print(
        f"{label}: {result['calls']} complete windows, {result['window_cycles']} cycles"
    )


if __name__ == "__main__":
    main()
