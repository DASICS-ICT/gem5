# SPDX-License-Identifier: BSD-3-Clause
"""Run both protected gates in the mainline v5_full model."""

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


def install_observer(batch):
    lib = ctypes.CDLL(str(batch / "observer.so"))
    ptr = ctypes.POINTER(ctypes.c_uint64)
    lib.install_joint_observer.argtypes = [
        ctypes.c_char_p,
        ptr,
        ctypes.c_size_t,
        ptr,
    ]
    lib.install_joint_observer.restype = ctypes.c_int
    lib.flush_joint_observer.argtypes = []
    lib.flush_joint_observer.restype = ctypes.c_int
    symbols = json.loads((batch / "markers.json").read_text())
    tracked = [v for k, v in symbols.items() if not k.startswith("__")]
    policy = [
        symbols[f"{kind}_{operation}"]
        for kind in ("setup", "chroma")
        for operation in ("regloan_cfg", "leave")
    ]
    instantiate, simulate = m5.instantiate, m5.simulate

    def attach(*args, **kwargs):
        result = instantiate(*args, **kwargs)
        path = Path(m5.options.outdir) / "gate-events.csv"
        rc = lib.install_joint_observer(
            bytes(path),
            (ctypes.c_uint64 * len(tracked))(*tracked),
            len(tracked),
            (ctypes.c_uint64 * 4)(*policy),
        )
        if rc:
            raise RuntimeError(f"Could not attach gate probes: {rc}")
        return result

    def flush(*args, **kwargs):
        result = simulate(*args, **kwargs)
        if lib.flush_joint_observer():
            raise OSError("Could not flush the gate trace")
        return result

    m5.instantiate, m5.simulate = attach, flush


if __name__ == "__m5_main__":
    install_observer(Path(os.environ["JOINT_BATCH"]))
    cpu = dict(
        PROFILE["cpu"], dasicsSaveProbe=True, dasicsNumBorrowCandidates=31
    )
    run_model(dict(PROFILE, cpu=cpu), dasics_init=True)
