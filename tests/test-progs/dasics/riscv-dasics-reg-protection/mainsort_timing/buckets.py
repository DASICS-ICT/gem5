# SPDX-License-Identifier: BSD-3-Clause
"""Measure mainSort at matching retired bucket boundaries on input.program."""

import argparse
import configparser
import csv
import filecmp
import json
import os
import re
import subprocess
from bisect import bisect_right
from collections import Counter
from itertools import zip_longest
from pathlib import Path

from elftools.elf.elffile import ELFFile

MODES = ("sw", "off", "on")
PHASES = ("small_bucket_sort", "scan_reorder_ptr", "update_quadrant")
# Offsets and little-endian instructions in the protected mainSort body.
# Verify the compiler layout before attributing cycles to source phases.
CODE = {
    "original_reject_instruction": (0xBA, "6117"),
    "bucket_entry": (0x408, "832b0a00"),
    "ptr_phase": (0x85A, "8567"),
    "quadrant_phase": (0x9E4, "8547"),
    "bucket_done": (0xD0E, "4677"),
}
LEGACY = (
    "sort_gate",
    "gate_call",
    "b_main_sort",
    "gate_return",
    "gate_ret",
    "sort_assert_fail",
    "original_reject_instruction",
)
MARKER = re.compile(
    r"^\s*(\d+):\s+\S+: retired pc=(0x[0-9a-fA-F]+) count=(\d+)\b"
)
GROUPS = {(113, 128): -11714, (209, 224): 25079}


def check(condition, detail):
    if not condition:
        raise ValueError(detail)


def addresses(elf):
    with elf.open("rb") as stream:
        image = ELFFile(stream)
        sym = image.get_section_by_name(".symtab")
        markers = {
            name: sym.get_symbol_by_name(name)[0]["st_value"]
            for name in LEGACY
            if name not in CODE
        }
        section = image.get_section_by_name(".sort_code")
        data = section.data()
        for name, (offset, encoding) in CODE.items():
            pc = markers["b_main_sort"] + offset
            begin = pc - section["sh_addr"]
            word = bytes.fromhex(encoding)
            check(
                data[begin : begin + len(word)] == word,
                f"{elf}: unexpected {name} at {pc:#x}",
            )
            markers[name] = pc
    return markers


def retirements(m5out):
    with (m5out / "retire.log").open() as stream:
        for line in stream:
            if "retired pc=" in line:
                match = MARKER.match(line)
                check(match, f"{m5out}: invalid retirement record")
                tick, pc, occurrence = match.groups()
                yield int(tick), int(pc, 16), int(occurrence)


def config(m5out, mode, elf):
    ini = configparser.ConfigParser(interpolation=None)
    with (m5out / "config.ini").open() as stream:
        ini.read_file(stream)
    cpu = ini["system.cpu"]
    keys = (
        "numROBEntries",
        "numPhysIntRegs",
        "numPhysFloatRegs",
        "numThreads",
        "dasicsNumBorrowCandidates",
    )
    check(
        tuple(cpu.getint(k) for k in keys) == (96, 128, 160, 1, 31)
        and cpu.getboolean("dasicsSaveProbe") == (mode == "on")
        and ini[cpu["clk_domain"]].getint("clock") == 500,
        f"{m5out}: incorrect v5_full configuration",
    )
    check(
        Path(ini["system.cpu.workload"]["executable"]).samefile(elf),
        f"{m5out}: workload changed",
    )


def simulate(base, mode):
    root = base / "bzip-main-sort"
    repo = Path(
        subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"], text=True
        ).strip()
    )
    spec = Path(os.environ.get("V5_SPEC_ROOT", repo / "tests/test-progs/spec"))
    out = Path("buckets", mode).resolve()
    m5 = out / "m5out"
    work = out / "work"
    work.mkdir(parents=True)
    (work / "input.program").symlink_to(
        (spec / "riscv-bzip2/data/all/input/input.program").resolve(
            strict=True
        )
    )
    elf = root / "build" / ("sw.elf" if mode == "sw" else "hw.elf")
    markers = addresses(elf)
    cmd = [
        str(repo / "build/RISCV_DASICS/gem5.opt"),
        "--listener-mode=off",
        f"--outdir={m5}",
        "--debug-flags=PcCountTracker",
        "--debug-file=retire.log",
        str(base / "pressure_config.py"),
        "--workdir",
        str(work),
        "--stdout",
        str(work / "stdout"),
        "--stderr",
        str(work / "stderr"),
    ]
    for name, pc in markers.items():
        cmd.extend(("--retired-pc", f"{name}={pc:#x}"))
    cmd.extend((str(elf), "input.program", "5"))
    (out / "command.json").write_text(json.dumps(cmd, indent=2) + "\n")
    with (out / "gem5.log").open("w") as log:
        subprocess.run(
            cmd,
            check=True,
            timeout=3300,
            stdout=log,
            stderr=subprocess.STDOUT,
            env=os.environ | {"REAL_PRF_BORROW": str(int(mode == "on"))},
        )
    config(m5, mode, elf)
    prior = root / "runs" / mode
    check(
        "Guest exit code: 0" in (out / "gem5.log").read_text(),
        f"{mode}: guest exit",
    )
    for name in (
        "block.bin",
        "quadrant.bin",
        "budget.bin",
        "ftab.bin",
        "ptr.bin",
    ):
        check(
            filecmp.cmp(
                work / name, root / "capture/after" / name, shallow=False
            ),
            f"{mode}: {name} differs from QEMU",
        )
    for name in ("borrower-retire.csv", "prefix-events.csv"):
        check(
            filecmp.cmp(m5 / name, prior / "m5out" / name, shallow=False),
            f"{mode}: {name} differs",
        )
    check(
        (work / "stdout").read_bytes() == (prior / "work/stdout").read_bytes(),
        f"{mode}: guest stdout differs",
    )
    targets = {markers[k] for k in LEGACY}
    actual = (r for r in retirements(m5) if r[1] in targets)
    count = 0
    for old, new in zip_longest(retirements(prior / "m5out"), actual):
        check(
            old == new, f"{mode}: baseline retirement {old} changed to {new}"
        )
        count += 1
    check(count == 125000, f"{mode}: incomplete retirement trace")
    pattern = r"^system\.cpu\.numCycles\s+(\d+)"
    cycles = [
        re.findall(pattern, (o / "stats.txt").read_text(), re.M)
        for o in (m5, prior / "m5out")
    ]
    check(
        len(cycles[0]) == 1 and cycles[0] == cycles[1],
        f"{mode}: total cycle mismatch",
    )
    print(
        f"{mode}: {count} retirement records and {cycles[0][0]} cycles verified"
    )


def boundaries(directory, markers, inner):
    sequence = (
        ["original_reject_instruction"]
        + (
            ["bucket_entry", "ptr_phase", "quadrant_phase"]
            if inner
            else ["bucket_entry"]
        )
        * 256
        + ["bucket_done", "gate_return"]
    )
    names = {markers[s]: s for s in set(sequence)}
    times = []
    counts = Counter()
    for tick, pc, occurrence in retirements(directory):
        if pc not in names:
            continue
        name = names[pc]
        counts[name] += 1
        check(
            occurrence == counts[name], f"{directory}: nonconsecutive {name}"
        )
        if name == "original_reject_instruction" and occurrence < 124995:
            continue
        index = len(times)
        check(
            index < len(sequence) and sequence[index] == name,
            f"{directory}: unexpected {name} at marker {index}",
        )
        check(
            tick % 500 == 0 and (not times or tick // 500 >= times[-1]),
            f"{directory}: bad tick",
        )
        times.append(tick // 500)
    check(len(times) == len(sequence), f"{directory}: incomplete loop")
    return times


def write(out, filename, rows):
    with (out / filename).open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def analyze(base, out, outer, inner):
    build = base / "bzip-main-sort/build"
    bounds = {}
    phases = {}
    for mode in MODES:
        elf = build / ("sw.elf" if mode == "sw" else "hw.elf")
        markers = addresses(elf)
        m5 = outer / mode / "m5out"
        config(m5, mode, elf)
        bounds[mode] = boundaries(m5, markers, False)
        if mode != "sw" or inner == outer:
            m5 = inner / mode / "m5out"
            config(m5, mode, elf)
            expanded = boundaries(m5, markers, True)
            check(
                [expanded[0], *expanded[1:-2:3], *expanded[-2:]]
                == bounds[mode],
                f"{mode}: inner phase and outer ticks differ",
            )
            phases[mode] = expanded

    def segment(label, begin, end):
        values = {m: v[end] - v[begin] for m, v in bounds.items()}
        return dict(
            segment=label,
            **values,
            off_minus_sw=values["off"] - values["sw"],
            on_minus_off=values["on"] - values["off"],
        )

    singles = [segment(str(i), i, i + 1) for i in range(1, 257)]
    before, after = segment("before_buckets", 0, 1), segment(
        "after_buckets", 257, 258
    )
    groups = [segment(f"{i}-{i+15}", i, i + 16) for i in range(1, 257, 16)]
    all_rows = [before, *groups, after]
    for k, expected in (
        ("sw", 80053771),
        ("off", 80209427),
        ("on", 80217535),
        ("off_minus_sw", 155656),
        ("on_minus_off", 8108),
    ):
        check(
            sum(r[k] for r in all_rows) == expected,
            f"reference total for {k} changed",
        )
    out.mkdir(parents=True, exist_ok=True)
    write(out, "buckets.csv", [before, *singles, after])
    write(out, "groups.csv", all_rows)
    inner_rows = []
    for n in range(1, 257):
        for j, name in enumerate(PHASES):
            i = 1 + 3 * (n - 1) + j
            values = {
                m: phases[m][i + 1] - phases[m][i] for m in ("off", "on")
            }
            inner_rows.append(
                dict(
                    bucket=n,
                    phase=name,
                    **values,
                    on_minus_off=values["on"] - values["off"],
                )
            )
        for k in ("off", "on", "on_minus_off"):
            check(
                sum(r[k] for r in inner_rows[-3:]) == singles[n - 1][k],
                f"bucket {n} total for {k} changed",
            )
    write(out, "phase-buckets.csv", inner_rows)
    totals = []
    for lo, hi in GROUPS:
        subset = [r for r in inner_rows if lo <= r["bucket"] <= hi]
        for name in (*PHASES, "total"):
            parts = (
                subset
                if name == "total"
                else [r for r in subset if r["phase"] == name]
            )
            values = {
                k: sum(r[k] for r in parts)
                for k in ("off", "on", "on_minus_off")
            }
            totals.append(dict(buckets=f"{lo}-{hi}", phase=name, **values))
        check(
            totals[-1]["on_minus_off"] == GROUPS[lo, hi],
            f"reference delta for {lo}-{hi} changed",
        )
    write(out, "phase-groups.csv", totals)
    # A tick on a marker belongs to the new phase, using half-open intervals.
    times = phases["on"][1:-1]
    overlay = Counter()
    with (inner / "on/m5out/prefix-events.csv").open() as stream:
        for r in csv.DictReader(stream):
            tick = int(r["tick"])
            index = bisect_right(times, tick // 500) - 1
            if 0 <= index < len(times) - 1:
                n = index // 3 + 1
                if any(lo <= n <= hi for lo, hi in GROUPS):
                    overlay[
                        n,
                        PHASES[index % 3],
                        r["stage"],
                        r["kind"],
                        tick == times[index] * 500,
                    ] += 1
    with (out / "phase-prefix-events.csv").open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            ("bucket", "phase", "stage", "kind", "on_boundary", "count")
        )
        for k, count in sorted(overlay.items()):
            writer.writerow((*k, count))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sim = sub.add_parser("simulate")
    sim.add_argument("mode", choices=MODES)
    analysis = sub.add_parser("analyze")
    analysis.add_argument("output", type=Path)
    analysis.add_argument("--outer-traces", type=Path)
    analysis.add_argument("--inner-traces", type=Path)
    args = parser.parse_args()
    base = Path(os.environ["DASICS_REAL_BATCH"]).resolve(strict=True)
    if args.action == "simulate":
        simulate(base, args.mode)
    else:
        outer = (args.outer_traces or args.output).resolve()
        inner = (args.inner_traces or outer).resolve()
        analyze(base, args.output, outer, inner)


if __name__ == "__main__":
    main()
