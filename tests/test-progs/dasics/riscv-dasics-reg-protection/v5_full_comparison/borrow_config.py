# SPDX-License-Identifier: BSD-3-Clause
import sys
from pathlib import Path

repo = next(
    p
    for p in Path(__file__).resolve().parents
    if (p / "configs/spec/spec_platform.py").is_file()
)
sys.path[:0] = [str(repo / "configs/spec"), str(repo / "configs/dasics")]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from prefix_probe import enable_prefix_probes
from riscv_dasics_o3_v5_full import PROFILE
from spec_platform import run_model

if __name__ == "__m5_main__":
    enable_prefix_probes()
    cpu = dict(
        PROFILE["cpu"], dasicsSaveProbe=True, dasicsNumBorrowCandidates=31
    )
    run_model(dict(PROFILE, cpu=cpu), dasics_init=True)
