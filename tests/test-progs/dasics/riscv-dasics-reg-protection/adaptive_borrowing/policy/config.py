# SPDX-License-Identifier: BSD-3-Clause
"""Run a protected workload on the unchanged v5_full resources."""

import os
import sys
from pathlib import Path

batch = Path(__file__).resolve().parent
repo = next(
    p for p in batch.parents if (p / "configs/spec/spec_platform.py").is_file()
)
sys.path[:0] = [
    str(batch),
    str(repo / "configs/spec"),
    str(repo / "configs/dasics"),
]
from prefix_probe import enable_prefix_probes
from riscv_dasics_o3_v5_full import PROFILE
from spec_platform import run_model

if __name__ == "__m5_main__":
    policy = os.environ["MAINSORT_ADAPTIVE_POLICY"]
    if policy not in ("sw", "off", "0", "1", "adaptive"):
        raise ValueError(f"Unknown borrowing policy {policy}")
    enable_prefix_probes()
    cpu = dict(
        PROFILE["cpu"],
        dasicsSaveProbe=policy not in ("sw", "off"),
        dasicsAdaptiveIntBorrow=policy == "adaptive",
        dasicsNumBorrowCandidates=31,
        dasicsBorrowWaitCycles=int(policy == "1"),
    )
    assert tuple(
        cpu[k] for k in ("numROBEntries", "numPhysIntRegs", "numPhysFloatRegs")
    ) == (96, 128, 160)
    run_model(dict(PROFILE, cpu=cpu), dasics_init=True)
