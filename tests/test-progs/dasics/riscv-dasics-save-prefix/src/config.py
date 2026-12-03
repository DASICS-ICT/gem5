# SPDX-License-Identifier: BSD-3-Clause
"""Run the SAVE probes on the v5_full register-pressure model."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5] / "configs/dasics"))
from dasics_platform import run_model
from riscv_dasics_o3_v5_full import PROFILE

if __name__ == "__m5_main__":
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--float-regs", type=int)
    parser.add_argument(
        "--no-borrow",
        action="store_true",
        help="keep protected values in their physical registers",
    )
    args, remaining = parser.parse_known_args()
    cpu = PROFILE["cpu"] | {
        "numROBEntries": 128,
        "numPhysIntRegs": 56,
        "dasicsSaveProbe": not args.no_borrow,
        "dasicsNumBorrowCandidates": 31,
    }
    if args.float_regs is not None:
        cpu["numPhysFloatRegs"] = args.float_regs
    run_model(PROFILE | {"cpu": cpu}, argv=remaining)
