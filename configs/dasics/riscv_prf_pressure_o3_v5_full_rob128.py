# SPDX-License-Identifier: BSD-3-Clause
"""Run the v5_full register-pressure experiment with a 128-entry ROB."""

import argparse

from dasics_platform import run_model
from riscv_dasics_o3_v5_full import PROFILE

if __name__ == "__m5_main__":
    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--int-regs", type=int, default=128, metavar="N")
    borrow = parser.add_mutually_exclusive_group()
    borrow.add_argument(
        "--borrow-candidates",
        type=int,
        choices=range(32),
        metavar="N",
        help="consider 0-31 registers: s0, s1, then the remaining x1-x31 in order",
    )
    borrow.add_argument(
        "--borrow-s0",
        dest="borrow_candidates",
        action="store_const",
        const=1,
        help="equivalent to --borrow-candidates 1",
    )
    args, remaining = parser.parse_known_args()
    if not 48 <= args.int_regs <= 128:
        parser.error("expected 48 to 128 integer physical registers")
    cpu = PROFILE["cpu"] | {
        "numROBEntries": 128,
        "numPhysIntRegs": args.int_regs,
    }
    if args.borrow_candidates is not None:
        cpu["dasicsSaveProbe"] = True
        cpu["dasicsNumBorrowCandidates"] = args.borrow_candidates
    run_model(PROFILE | {"cpu": cpu}, argv=remaining)
