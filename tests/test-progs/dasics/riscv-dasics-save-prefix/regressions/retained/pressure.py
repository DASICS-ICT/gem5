# SPDX-License-Identifier: BSD-3-Clause
"""Force SQ saturation and cache retries in the mixed SAVE regression."""

import runpy
import sys
from pathlib import Path

import m5
from m5.objects import (
    NULL,
    Root,
)

here = Path(__file__).resolve()
sys.path.insert(0, str(here.parents[6] / "configs/dasics"))
from riscv_dasics_o3_v5_full import PROFILE

if __name__ == "__m5_main__":
    # Local to this guest. Keep the regular v5_full profile unchanged.
    PROFILE["cpu"]["SQEntries"] = 16
    instantiate = m5.instantiate

    def stress_cache(*args, **kwargs):
        cache = Root.getInstance().system.cpu.dcache
        cache.size = "2KiB"
        cache.assoc = 2
        cache.mshrs = 2
        cache.tgts_per_mshr = 2
        cache.prefetcher = NULL
        return instantiate(*args, **kwargs)

    m5.instantiate = stress_cache
    runpy.run_path(
        str(here.parents[2] / "src/config.py"), run_name="__m5_main__"
    )
