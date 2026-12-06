# SPDX-License-Identifier: BSD-3-Clause
"""Run a protected SE workload and trace genuine v5_full borrow events."""

import ctypes
import os
import sys
from pathlib import Path

import m5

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


def enable_observers():
    enable_prefix_probes()
    # The shared probe already records SAVE/LOAD. Identify each borrower
    # that retired so a squashed owner is excluded from the paired results.
    initialize = m5.instantiate
    lib = ctypes.CDLL(str(batch / "libprefix_observer.so"))
    lib.install_borrower_observer.argtypes = [ctypes.c_char_p]
    lib.install_borrower_observer.restype = ctypes.c_bool

    def register(*args, **kwargs):
        result = initialize(*args, **kwargs)
        output = Path(m5.options.outdir).resolve() / "borrower-retire.csv"
        if not lib.install_borrower_observer(os.fsencode(output)):
            raise RuntimeError("Could not observe retired O3 borrowers")
        return result

    m5.instantiate = register


if __name__ == "__m5_main__":
    enable_observers()
    core = PROFILE["cpu"].copy()
    if tuple(
        core[k]
        for k in ("numROBEntries", "numPhysIntRegs", "numPhysFloatRegs")
    ) != (96, 128, 160):
        raise ValueError("This experiment requires the stock v5_full profile")
    setting = {"0": False, "1": True}[os.environ["REAL_PRF_BORROW"]]
    core.update(dasicsSaveProbe=setting, dasicsNumBorrowCandidates=31)
    run_model(dict(PROFILE, cpu=core), dasics_init=True)
