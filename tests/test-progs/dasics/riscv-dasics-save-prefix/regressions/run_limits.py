# SPDX-License-Identifier: BSD-3-Clause
"""Build and run, or replay, the per-bank SAVE admission cases."""

import argparse
import configparser
import gzip
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from itertools import (
    product,
    zip_longest,
)
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
REPO = SRC.parents[4]
TRACE = "save-prefix.trace.gz"
FLAGS = {
    "mix": "",
    "branch": "-DBRANCH_AT=13",
    "fault": "-DFAULT_AT=12",
    "fault-pair4": "-DFAULT_AT=4",
    "fault-pair18": "-DFAULT_AT=18",
}
LIMITS = {
    "default": None,
    "g0-f0": (0, 0),
    "g1-f1": (1, 1),
    "g2-f4": (2, 4),
    "g0-f2": (0, 2),
    "g2-f0": (2, 0),
}
STANDARD = ("mix", "branch", "fault")
CASES = [
    *product(STANDARD, LIMITS),
    ("fault-pair4", "g1-f1"),
    ("fault-pair18", "g2-f4"),
]


def same_unlimited_run(guest_dir):
    """Compare cycle counts and all timestamped bank events and ROB entries."""
    left, right = (guest_dir / key for key in ("default", "g0-f0"))

    def cycles(directory):
        rows = re.findall(
            r"^system\.cpu\.numCycles\s+(\d+)\b",
            (directory / "stats.txt").read_text(),
            re.MULTILINE,
        )
        if len(rows) != 1:
            raise ValueError(
                f"Expected one whole-run cycle count in {directory}"
            )
        return int(rows[0])

    def events(directory):
        with gzip.open(directory / TRACE, "rb") as trace:
            for line in trace:
                if (
                    b": PRF " in line
                    or b": FPR " in line
                    or b" into ROB." in line
                ):
                    yield line

    if cycles(left) != cycles(right):
        raise ValueError(
            f"Default and explicit zero cycles differ for {guest_dir}"
        )
    for index, (a, b) in enumerate(zip_longest(events(left), events(right))):
        if a != b:
            raise ValueError(
                f"Default and explicit zero differ at event {index} in {guest_dir}"
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run", type=Path, metavar="NEW_DIR")
    group.add_argument("--replay", type=Path, metavar="EXISTING_DIR")
    parser.add_argument(
        "--gem5", type=Path, default=REPO / "build/RISCV_DASICS/gem5.opt"
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=min(len(CASES), len(os.sched_getaffinity(0))),
    )
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    root = (args.run or args.replay).resolve()
    cross = os.environ.get("CROSS_COMPILE", "riscv64-linux-gnu-")
    guests = root / "guests"
    cases = CASES
    if args.replay and not (root / "cases/fault-pair18").exists():
        # Historic batches covered both peer limits in the same trace.
        cases = CASES[:-1]
    if args.run:
        root.mkdir(parents=True, exist_ok=False)
        guests.mkdir()
        for guest, flags in FLAGS.items():
            subprocess.run(
                [
                    "make",
                    "-C",
                    SRC,
                    "all",
                    "CPU=v5_full",
                    "SAVE_CASE=concurrent",
                    f"CPPFLAGS={flags}",
                    f"OUT={guests / (guest + '.elf')}",
                ],
                check=True,
            )

    def one(case):
        guest, setting = case
        directory = root / "cases" / guest / setting
        elf = guests / (guest + ".elf")
        checker = [
            sys.executable,
            "-B",
            SRC / "check_prefix.py",
            "--case",
            "concurrent",
            "--limit-regression",
            guest,
            cross + "nm",
        ]
        if LIMITS[setting] is not None:
            checker += ["--max-pending-borrows", *map(str, LIMITS[setting])]
        if args.run:
            directory.mkdir(parents=True)
            cmd = checker + [
                args.gem5.resolve(),
                SRC / "config.py",
                "--outdir",
                directory,
                elf,
            ]
            with (directory / "simulate.log").open("w") as log:
                subprocess.run(
                    cmd,
                    check=True,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=240,
                )
        else:
            if not elf.is_file():
                # Older run bundles store the guest outside the output tree.
                cfg = configparser.ConfigParser(interpolation=None)
                cfg.read(directory / "config.ini")
                elf = Path(cfg["system.workload"]["bootloader"])
            result = subprocess.run(
                checker + ["--trace", directory / TRACE, elf],
                capture_output=True,
                text=True,
            )
            if result.returncode:
                raise RuntimeError(f"{guest}/{setting}: {result.stderr}")
        return f"PASS {guest}/{setting}"

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for message in pool.map(one, cases):
            print(message, flush=True)
        list(
            pool.map(
                same_unlimited_run,
                (root / "cases" / guest for guest in STANDARD),
            )
        )
    print(
        f"{len(cases)} cases passed. Default and explicit zero matched for all three guests."
    )


if __name__ == "__main__":
    main()
