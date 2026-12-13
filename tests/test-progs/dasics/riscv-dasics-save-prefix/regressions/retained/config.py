# SPDX-License-Identifier: BSD-3-Clause
"""Replay the same mixed guest with a single non-branch redirect."""

import ctypes
import gzip
import re
import runpy
from pathlib import Path

import m5


def mixed_tick(trace):
    banks = set()
    with gzip.open(trace, "rt") as stream:
        for line in stream:
            match = re.match(r"\s*(\d+): \S+: (PRF|FPR) save-capture ", line)
            if match:
                banks.add(match[2])
                if len(banks) == 2:
                    # Let the second bank finish its capture before redirect.
                    return int(match[1]) + 1
    raise RuntimeError("No mixed SAVE captures in the reference trace")


if __name__ == "__m5_main__":
    out = Path(m5.options.outdir).resolve().parent
    library = ctypes.CDLL(str(out / "probe.so"))
    library.request_tc_squash.restype = None
    simulate = m5.simulate

    def inject():
        tick = mixed_tick(out / "reference/trace.gz")
        simulate(tick)
        if m5.curTick() != tick:
            raise RuntimeError("Simulation ended before the redirect")
        library.request_tc_squash()
        return simulate()

    m5.simulate = inject
    config = Path(__file__).resolve().parents[2] / "src/config.py"
    runpy.run_path(str(config), run_name="__m5_main__")
