"""Attach the production provenance watcher to a three-call bare-metal ELF."""

import ctypes
import os
import subprocess
import sys
from pathlib import Path

import m5

here = Path(__file__).resolve().parent
repo = Path(os.environ["GEM5_REPO_DIR"])
sys.path[:0] = [str(repo / "configs/dasics")]
from dasics_platform import run_model
from riscv_dasics_o3_v5_full import PROFILE

if __name__ == "__m5_main__":
    syms = subprocess.check_output(
        ["riscv64-linux-gnu-nm", "-n", sys.argv[-1]], text=True
    )
    symbols = {
        s.split()[2]: int(s.split()[0], 16)
        for s in syms.splitlines()
        if len(s.split()) == 3
    }
    lib = ctypes.CDLL(str(here / "observer.so"))
    u = ctypes.c_uint64
    lib.install_provenance.argtypes = [
        ctypes.c_char_p,
        ctypes.POINTER(u),
        u,
        u,
        u,
        u,
    ]
    original = m5.instantiate

    def attach(*arg, **kw):
        r = original(*arg, **kw)
        table = [
            symbols["obs_" + name]
            for name in ("gate", "protect", "leave", "ret")
        ] + [0] * 4
        out = Path(m5.options.outdir) / "provenance.csv"
        if lib.install_provenance(
            bytes(out),
            (u * 8)(*table),
            symbols["context_frame"],
            symbols["obs_boundary"],
            2,
            3,
        ):
            raise ValueError("Could not attach sanity probe")
        return r

    m5.instantiate = attach
    run_model(
        PROFILE
        | {
            "cpu": dict(
                PROFILE["cpu"],
                dasicsSaveProbe=True,
                dasicsNumBorrowCandidates=31,
                dasicsIntLoanBudget=1,
            )
        }
    )
    if lib.flush_provenance():
        raise RuntimeError("Incomplete sanity observation")
