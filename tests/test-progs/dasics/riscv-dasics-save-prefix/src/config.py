# SPDX-License-Identifier: BSD-3-Clause
"""Run the wrong-path SAVE probe on the v5_full register-pressure model."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[5] / "configs/dasics"))
from dasics_platform import run_model
from riscv_dasics_o3_v5_full import PROFILE

if __name__ == "__m5_main__":
    cpu = PROFILE["cpu"] | {
        "numROBEntries": 128,
        "numPhysIntRegs": 56,
        "dasicsSaveProbe": True,
    }
    run_model(PROFILE | {"cpu": cpu})
