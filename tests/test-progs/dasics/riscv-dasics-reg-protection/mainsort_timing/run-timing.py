# SPDX-License-Identifier: BSD-3-Clause
"""Run the unchanged protected mainSort ELF and check the complete call."""

import argparse
import configparser
import csv
import filecmp
import json
import os
import re
import subprocess
from collections import Counter
from itertools import zip_longest
from pathlib import Path

from elftools.elf.elffile import ELFFile

BATCH = Path(__file__).resolve().parent
PRIOR = Path(os.environ["DASICS_REAL_BATCH"]).resolve()
SORT = PRIOR / "bzip-main-sort"
BIN = BATCH / "observer-source/build/RISCV_DASICS/gem5.opt"
MARKERS = [
    "sort_gate",
    "gate_call",
    "b_main_sort",
    "gate_return",
    "gate_ret",
    "sort_assert_fail",
]
BUFFERS = ("block.bin", "quadrant.bin", "ptr.bin", "budget.bin", "ftab.bin")
DATA = {"program": ("input.program", "5"), "dryer": ("dryer.jpg", "2")}


def marker_events(path):
    marker = re.compile(r"^(\d+): .*?retired pc=(0x[0-9a-fA-F]+)\b")
    with path.open() as stream:
        for row in stream:
            hit = marker.search(row)
            if hit:
                yield int(hit[1]), int(hit[2], 16)


def total_cycles(path):
    matches = re.findall(
        r"^system\.cpu\.numCycles\s+(\d+)\b", path.read_text(), re.M
    )
    if len(matches) != 1:
        raise ValueError(f"{path}: expected one cycle count")
    return int(matches[0])


def run(dataset, mode):
    result = BATCH / dataset / mode
    result.mkdir(parents=True, exist_ok=False)
    work = result / "work"
    timing = result / "timing"
    out = result / "m5out"
    work.mkdir()
    timing.mkdir()
    prior_root = SORT if dataset == "program" else SORT / "dryer"
    before = prior_root / "runs" / mode
    oracle = prior_root / "capture" / "after"
    expected = json.loads((before / "raw-summary.json").read_text())

    elf = SORT / "build/hw.elf"
    with elf.open("rb") as stream:
        sym = ELFFile(stream).get_section_by_name(".symtab")
        pcs = {k: sym.get_symbol_by_name(k)[0]["st_value"] for k in MARKERS}
    filename, repeats = DATA[dataset]
    (work / filename).symlink_to(
        (before / "work" / filename).resolve(strict=True)
    )
    hot = int(expected["original_reject_pc"], 0)
    cmd = [
        str(BIN),
        "--listener-mode=off",
        f"--outdir={out}",
        "--debug-flags=PcCountTracker",
        "--debug-file=retire.log",
        str(PRIOR / "pressure_config.py"),
        "--workdir",
        str(work),
        "--stdout",
        str(work / "stdout"),
        "--stderr",
        str(work / "stderr"),
    ]
    for k, pc in dict(pcs, original_reject_instruction=hot).items():
        cmd.extend(["--retired-pc", f"{k}={pc:#x}"])
    cmd.extend([str(elf), filename, repeats])
    enabled = str(int(mode == "on"))
    env = os.environ | dict(
        REAL_PRF_BORROW=enabled,
        REAL_PRF_INT="128",
        REAL_PRF_FP="160",
        TIMING_DIR=str(timing),
        TIMING_OWNERS=str(prior_root / "retired-borrowers.csv"),
        TIMING_BORROW=enabled,
    )
    (result / "command.json").write_text(json.dumps(cmd, indent=2) + "\n")
    with (result / "gem5.log").open("w") as stream:
        subprocess.run(
            cmd,
            env=env,
            stdout=stream,
            stderr=subprocess.STDOUT,
            timeout=3900,
            check=True,
        )
    if (
        "because exiting with last active thread context. Guest exit code: 0"
        not in (result / "gem5.log").read_text()
    ):
        raise ValueError(f"{result}: guest did not exit successfully")
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(out / "config.ini")
    cpu = cfg["system.cpu"]
    assert [
        cpu.getint(k)
        for k in (
            "numROBEntries",
            "numPhysIntRegs",
            "numPhysFloatRegs",
            "numThreads",
        )
    ] == [96, 128, 160, 1]
    assert cpu.getboolean("dasicsSaveProbe") == (mode == "on")
    assert Path(cfg["system.cpu.workload"]["executable"]).samefile(elf)
    assert cpu.getint("dasicsNumBorrowCandidates") == 31
    for name in BUFFERS:
        if not filecmp.cmp(work / name, oracle / name, shallow=False):
            raise ValueError(f"{dataset}/{mode}: QEMU buffer differs: {name}")
    if not filecmp.cmp(work / "stdout", before / "work/stdout", shallow=False):
        raise ValueError(f"{dataset}/{mode}: stdout differs from prior gate")
    for key in ("prefix-events.csv", "borrower-retire.csv"):
        if not filecmp.cmp(out / key, before / "m5out" / key, shallow=False):
            raise ValueError(
                f"{dataset}/{mode}: prefix evidence changed: {key}"
            )
    hits = Counter()
    stamps = {}
    for seq, (old, new) in enumerate(
        zip_longest(
            marker_events(before / "m5out/retire.log"),
            marker_events(out / "retire.log"),
        ),
        1,
    ):
        if new != old:
            raise ValueError(
                f"{dataset}/{mode}: retirement marker {seq} differs: {old} vs {new}"
            )
        tick, pc = new
        hits[pc] += 1
        if pc != hot:
            stamps[pc] = tick
    assert (
        hits[hot] == expected["hotretire"]
        and hits[pcs["sort_assert_fail"]] == 0
    )
    for k, t in expected["stats"].items():
        assert hits[pcs[k]] == 1 and stamps[pcs[k]] == t, (dataset, mode, k, t)
    cycles = total_cycles(out / "stats.txt")
    assert cycles == total_cycles(before / "m5out/stats.txt")
    written_sizes = {k: (work / k).stat().st_size for k in BUFFERS}
    report = dict(
        stats=stamps,
        dataset=dataset,
        compared_retirement_markers=sum(hits.values()),
        whole_program_cycles=cycles,
        qemu_buffer_sizes=written_sizes,
    )
    (result / "raw-summary.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(
        f"{dataset}/{mode}: {sum(hits.values())} marker events, {cycles} cycles, {sum(written_sizes.values())} QEMU bytes identical",
        flush=True,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("dataset", choices=DATA)
    p.add_argument("mode", choices=("off", "on"))
    args = p.parse_args()
    run(args.dataset, args.mode)
