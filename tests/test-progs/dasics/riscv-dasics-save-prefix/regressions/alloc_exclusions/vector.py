# SPDX-License-Identifier: BSD-3-Clause
"""Leave one vector destination free in the exclusion test."""

import runpy
import sys
from pathlib import Path

here = Path(__file__).resolve()
sys.path.insert(0, str(here.parents[6] / "configs/dasics"))
from riscv_dasics_o3_v5_full import PROFILE

if __name__ == "__m5_main__":
    # O3 reserves 32 architectural and eight internal vector registers.
    PROFILE["cpu"]["numPhysVecRegs"] = 41
    runpy.run_path(
        str(here.parents[2] / "src/config.py"), run_name="__m5_main__"
    )
