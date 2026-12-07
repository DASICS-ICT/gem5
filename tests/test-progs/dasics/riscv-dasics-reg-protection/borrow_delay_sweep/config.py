# SPDX-License-Identifier: BSD-3-Clause
"""Select the register-loan policy on the stock v5_full core."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pressure_config import (
    PROFILE,
    enable_observers,
    run_model,
)

if __name__ == "__m5_main__":
    policy = os.environ["MAINSORT_BORROW_POLICY"]
    if policy not in {"off", *map(str, range(9))}:
        raise ValueError(f"Unexpected register-loan policy: {policy}")
    cpu = dict(
        PROFILE["cpu"],
        dasicsSaveProbe=policy != "off",
        dasicsNumBorrowCandidates=31,
        dasicsBorrowWaitCycles=0 if policy == "off" else int(policy),
    )
    keys = ("numROBEntries", "numPhysIntRegs", "numPhysFloatRegs")
    if tuple(cpu[k] for k in keys) != (96, 128, 160):
        raise ValueError("This experiment requires the stock v5_full profile")
    enable_observers()
    run_model(dict(PROFILE, cpu=cpu), dasics_init=True)
