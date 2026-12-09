# SPDX-License-Identifier: BSD-3-Clause
"""Attach a commit-only observer to a full v5_full timing run."""

import ctypes
import json
import os
import sys
from pathlib import Path

import m5

repo = Path(os.environ["GEM5_REPO_DIR"])
sys.path[:0] = [str(repo / "configs/spec"), str(repo / "configs/dasics")]
from riscv_dasics_o3_v5_full import PROFILE
from spec_platform import run_model


def attach_observer(batch, case):
    lib = ctypes.CDLL(str(batch / "heldout-observer.so"))
    u64 = ctypes.c_uint64
    lib.install_heldout_observer.argtypes = [
        ctypes.c_char_p,
        ctypes.POINTER(u64),
        ctypes.c_size_t,
        u64,
        u64,
        u64,
    ]
    lib.install_heldout_observer.restype = ctypes.c_int
    lib.flush_heldout_observer.argtypes = []
    lib.flush_heldout_observer.restype = ctypes.c_int
    symbols = json.loads((case / "markers.json").read_text())
    boundary = symbols["heldout_mb_boundary"]
    tracked = sorted(
        {
            v
            for k, v in symbols.items()
            if not k.startswith("__") and v != boundary
        }
    )
    roi = json.loads((batch / "roi-boundaries.json").read_text())
    instantiate, simulate = m5.instantiate, m5.simulate

    def attach(*args, **kwargs):
        result = instantiate(*args, **kwargs)
        path = Path(m5.options.outdir) / "roi-retire.csv"
        code = lib.install_heldout_observer(
            bytes(path),
            (u64 * len(tracked))(*tracked),
            len(tracked),
            boundary,
            roi["begin_visit"],
            roi["end_visit"],
        )
        if code:
            raise RuntimeError(f"Cannot install held-out ROI probe ({code})")
        return result

    def finish(*args, **kwargs):
        result = simulate(*args, **kwargs)
        if lib.flush_heldout_observer():
            raise RuntimeError(
                "Incomplete held-out macroblock retirement interval"
            )
        return result

    m5.instantiate, m5.simulate = attach, finish


if __name__ == "__m5_main__":
    case = Path(os.environ["HELDOUT_CASE"])
    attach_observer(case.parent, case)
    cpu = dict(
        PROFILE["cpu"],
        dasicsSaveProbe=case.name not in ("sw", "off"),
        dasicsNumBorrowCandidates=31,
    )
    run_model(dict(PROFILE, cpu=cpu), dasics_init=True)
