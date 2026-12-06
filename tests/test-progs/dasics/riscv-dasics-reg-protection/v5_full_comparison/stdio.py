# SPDX-License-Identifier: BSD-3-Clause
"""Replay the published full printf/memcpy calls with identical guests."""

import argparse
import configparser
import csv
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path

BATCH = Path(__file__).resolve().parent
FAMILY = next(p for p in BATCH.parents if (p / "riscv-dasics-memcpy").is_dir())
REPO = FAMILY.parents[2]
PRINTF = FAMILY / "riscv-dasics-printf"
MEMCPY = FAMILY / "riscv-dasics-memcpy"
sys.path[:0] = [str(PRINTF), str(MEMCPY)]
import check as guest
import measure as memcpy
import measure_roi as roi
import roi_check as printf_checks
import verify_memcpy as copy_checks


class SimulatorCommands:
    """Run the standard guest validators against the selected simulator."""

    def __init__(self, variant):
        self.variant = variant

    def __getattr__(self, attribute):
        return getattr(subprocess, attribute)

    def run(self, command, *args, **kwargs):
        cmd = list(map(str, command))
        if cmd[0] != str(REPO / "build/RISCV_DASICS/gem5.opt"):
            return subprocess.run(cmd, *args, **kwargs)
        if self.variant.startswith("old-"):
            cmd[0] = str(BATCH / "old-gem5.opt")
        if self.variant == "new-on":
            cmd[cmd.index(str(roi.CONFIG))] = str(BATCH / "borrow_config.py")
        m5out = next(
            Path(i.split("=", 1)[1]) for i in cmd if i.startswith("--outdir=")
        )
        (m5out.parent / "command.json").write_text(
            json.dumps(cmd, indent=2) + "\n"
        )
        return subprocess.run(cmd, *args, **kwargs)


def check_config(path, variant):
    ini = configparser.ConfigParser(interpolation=None)
    ini.read(path)
    cpu = ini["system.cpu"]
    assert [
        cpu.getint(n)
        for n in (
            "numROBEntries",
            "numPhysIntRegs",
            "numPhysFloatRegs",
            "numThreads",
        )
    ] == [96, 128, 160, 1]
    if variant.startswith("new-"):
        assert cpu.getboolean("dasicsSaveProbe") == (variant == "new-on")
        if variant == "new-on":
            assert cpu.getint("dasicsNumBorrowCandidates") == 31
    else:
        assert "dasicsSaveProbe" not in cpu


def measure_job(base, variant, policy, size, count):
    if size is None:
        result = roi.run_one(base, policy, count, full=True)
        directory = base / f"{policy}-{count}"
        case = "printf"
    else:
        elf = MEMCPY / "build" / f"{policy}.elf"
        directory = base / f"{size}B-{policy}-{count}"
        result = memcpy.simulate(
            directory, policy, size, count, elf, memcpy.addresses(elf)
        )
        roi.require(result["status"] == "PASS", str(result))
        case = f"memcpy-{size}"
    check_config(directory / "m5out/config.ini", variant)
    stats = result["stats"]
    return dict(
        case=case,
        variant=variant,
        calls=count,
        warmup=128,
        cycles=stats[roi.CPU_CYCLES],
        instructions=stats[roi.COMMIT + "numInsts"],
        loads=stats[roi.COMMIT + "numLoadInsts"],
        stores=stats[roi.COMMIT + "numStoreInsts"],
        result=str((directory / "result.json").relative_to(BATCH)),
    )


def run(variant):
    policy = "sw" if variant.endswith("-sw") else "hw"
    base = BATCH / "stdio" / variant
    base.mkdir(parents=True, exist_ok=True)
    proxy = SimulatorCommands(variant)
    for module in (roi, memcpy, guest, copy_checks):
        module.subprocess = proxy
    functional = base / "functional"
    functional.mkdir()
    # Same register policy in sentinel and measured programs, with a 512B frame.
    gated = "dasics-sw" if policy == "sw" else "protected"
    elf = PRINTF / "build" / f"full-check-{policy}.elf"
    sentinels = printf_checks.read_layout(
        elf, policy, full=True, sentinels=True
    )
    timed = printf_checks.read_layout(
        PRINTF / "build" / f"full-{policy}.elf", policy, full=True
    )
    words = guest.run(
        argparse.Namespace(elf=elf, outdir=functional / "printf", mode=gated),
        full=True,
    )
    printf_checks.check_policy_trace(
        functional / "printf",
        sentinels.blocks,
        sentinels.gate_words,
        policy,
        full=True,
        probe_pcs=printf_checks.sentinel_pcs(sentinels.addresses, words),
    )
    for (sx, sy), (tx, ty) in zip(sentinels.blocks, timed.blocks, strict=True):
        assert [sentinels.gate_words[p] for p in range(sx, sy, 4)] == [
            timed.gate_words[p] for p in range(tx, ty, 4)
        ]
    check_config(functional / "printf/m5out/config.ini", variant)
    copy_layout = copy_checks.read_pair()[policy]
    workers = int(os.environ.get("STDIO_JOBS_PER_VARIANT", "4"))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(
                copy_checks.run_job, functional, policy, size, copy_layout
            )
            for size in memcpy.LENGTHS
        ]
        for future in futures:
            future.result()
        for size in memcpy.LENGTHS:
            check_config(
                functional / f"{policy}-{size}/m5out/config.ini", variant
            )
        print(
            f"{variant}: functional printf and all memcpy lengths passed",
            flush=True,
        )
        for group, counts in (("short", [4]), ("measurements", roi.COUNTS)):
            out = base / group
            out.mkdir()
            futures = [
                pool.submit(measure_job, out, variant, policy, size, n)
                for size, n in product((None, *memcpy.LENGTHS), counts)
            ]
            rows = [f.result() for f in futures]
            csv_path = out / "summary.csv"
            with csv_path.open("w", newline="") as sink:
                wr = csv.DictWriter(sink, fieldnames=list(rows[0]))
                wr.writeheader()
                wr.writerows(rows)
            print(f"{variant}: {group} {len(rows)} passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "variant", choices=("old-sw", "old-hw", "new-sw", "new-off", "new-on")
    )
    run(parser.parse_args().variant)
