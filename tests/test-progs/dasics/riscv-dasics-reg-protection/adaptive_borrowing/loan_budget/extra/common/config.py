# SPDX-License-Identifier: BSD-3-Clause

"""Observe a complete SPEC library call and its subsequent A-side reloads."""

import ctypes
import json
import os
import sys
from pathlib import Path

import m5

root = Path(os.environ["GEM5_REPO_DIR"])
sys.path[:0] = [str(root / "configs/spec"), str(root / "configs/dasics")]
from riscv_dasics_o3_v5_full import PROFILE
from spec_platform import run_model


def install_observer():
    obj = ctypes.CDLL(str(Path(__file__).resolve().with_name("observer.so")))
    u = ctypes.c_uint64
    obj.install_extra.argtypes = [
        ctypes.c_char_p,
        ctypes.POINTER(u),
        ctypes.POINTER(ctypes.c_char_p),
        ctypes.c_size_t,
    ]
    obj.install_extra.restype = ctypes.c_int
    obj.flush_extra.argtypes = []
    obj.flush_extra.restype = ctypes.c_int
    labels = json.loads(Path(os.environ["EXTRA_GUEST_SYMBOLS"]).read_text())[
        "markers"
    ]
    values = (u * len(labels))(
        *(int(x, 0) if isinstance(x, str) else x for x in labels.values())
    )
    names = (ctypes.c_char_p * len(labels))(*(k.encode() for k in labels))
    instantiate, simulate = m5.instantiate, m5.simulate

    def init(*a, **kw):
        rv = instantiate(*a, **kw)
        rc = obj.install_extra(
            bytes(Path(m5.options.outdir) / "committed.csv"),
            values,
            names,
            len(labels),
        )
        if rc:
            raise RuntimeError(f"observer attach failed: {rc}")
        return rv

    def flush(*a, **kw):
        rv = simulate(*a, **kw)
        if obj.flush_extra():
            raise RuntimeError("failed to flush Commit probe")
        return rv

    m5.instantiate, m5.simulate = init, flush


if __name__ == "__m5_main__":
    install_observer()
    cpu = dict(
        PROFILE["cpu"],
        dasicsSaveProbe=os.environ["EXTRA_MODE"] != "sw",
        dasicsNumBorrowCandidates=31,
        dasicsIntLoanBudget=int(os.environ["DASICS_BUDGET"]),
    )
    run_model(dict(PROFILE, cpu=cpu), dasics_init=True)
