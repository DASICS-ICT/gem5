"""Exercise quota accounting on the original single-hart v5_full resources."""

import os
import sys
from pathlib import Path

root = Path(os.environ["GEM5_REPO_DIR"])
sys.path[:0] = [str(root / "configs/dasics")]
from dasics_platform import run_model
from riscv_dasics_o3_v5_full import PROFILE

if __name__ == "__m5_main__":
    budget = int(os.environ["SANITY_BUDGET"])
    cpu = dict(
        PROFILE["cpu"],
        dasicsSaveProbe=True,
        dasicsNumBorrowCandidates=31,
        dasicsIntLoanBudget=budget,
    )
    assert [
        cpu[name]
        for name in ("numROBEntries", "numPhysIntRegs", "numPhysFloatRegs")
    ] == [96, 128, 160]
    run_model(PROFILE | {"cpu": cpu})
