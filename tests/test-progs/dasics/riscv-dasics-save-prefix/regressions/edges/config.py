# SPDX-License-Identifier: BSD-3-Clause
"""Run a guest or inject a test boundary into the initialized O3 CPU."""

import argparse
import ctypes
import gzip
import re
import sys
from pathlib import Path

import m5

sys.path.insert(0, str(Path(__file__).resolve().parents[6] / "configs/dasics"))
from dasics_platform import run_model
from riscv_dasics_o3_v5_full import PROFILE


def live_tick(path):
    """Locate two waiting owners with matching bank-local register indices."""
    row = re.compile(r"\s*(\d+): \S+: (PRF|FPR) ([\w-]+) (.+)")
    fields = re.compile(r"(\w+)=(\d+)")
    pending, waiting = {}, set()
    with gzip.open(path, "rt") as stream:
        for line in stream:
            match = row.match(line)
            if not match:
                continue
            tick, bank, name, data = match.groups()
            if name not in {
                "save-inject",
                "save-cancel",
                "save-retire",
                "borrow-wait",
            }:
                continue
            values = {k: int(v) for k, v in fields.findall(data)}
            owner = values["owner"]
            if name == "save-inject":
                pending[owner] = (bank, values["phys"])
            elif name in {"save-cancel", "save-retire"}:
                pending.pop(owner, None)
                waiting.discard(owner)
            else:
                waiting.add(owner)
                ordered = sorted(waiting & pending.keys())
                for pos, candidate in enumerate(ordered[1:-1], 1):
                    b, p = pending[candidate]
                    if any(
                        pending[older][0] != b and pending[older][1] == p
                        for older in ordered[:pos]
                    ):
                        return int(tick) + 1
    raise ValueError("No mixed-bank, same-register-index boundary found")


def install_probe(args):
    library = ctypes.CDLL(str(args.library.resolve()))
    simulate = m5.simulate

    def limited():
        if args.case == "partial-auto":
            library.cpu_period.restype = ctypes.c_uint64
            period = library.cpu_period()
            simulate(period)
            library.seed_decisions()
            simulate(period - 1)
            library.apply_boundary()
            simulate(2)
            library.check_training()
            print("PASS partial AUTO squash and training")
        else:
            simulate(live_tick(args.trace))
            library.split_live_reservations()
        raise SystemExit(0)

    m5.simulate = limited


if __name__ == "__m5_main__":
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument(
        "--case",
        choices=("partial-auto", "mixed-boundary", "owner-only"),
        required=True,
    )
    parser.add_argument("--library", type=Path)
    parser.add_argument("--trace", type=Path)
    args, remaining = parser.parse_known_args()
    cpu = PROFILE["cpu"] | {"dasicsSaveProbe": True}
    if args.case == "owner-only":
        # One ROB credit forces the SAVE to retire before owner dispatch.
        cpu.update(
            numROBEntries=1, numPhysFloatRegs=33, dasicsNumBorrowCandidates=31
        )
    else:
        if not args.library:
            parser.error("a native test requires --library")
        if args.case == "mixed-boundary":
            if not args.trace:
                parser.error("mixed-boundary requires --trace")
            cpu.update(
                numROBEntries=128,
                numPhysIntRegs=56,
                numPhysFloatRegs=48,
                dasicsNumBorrowCandidates=31,
            )
        install_probe(args)
    run_model(PROFILE | {"cpu": cpu}, argv=remaining)
