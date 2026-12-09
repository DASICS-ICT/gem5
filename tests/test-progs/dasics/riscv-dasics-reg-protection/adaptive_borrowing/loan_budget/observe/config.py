"""Instrument the held-out H.264 gate with ordinary and provenance probes."""

import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path

import m5

here = Path(__file__).resolve().parent
case = Path(os.environ["HELDOUT_CASE"]).resolve()
repo = Path(os.environ["GEM5_REPO_DIR"])
sys.path[:0] = [str(repo / "configs/spec"), str(repo / "configs/dasics")]
from riscv_dasics_o3_v5_full import PROFILE
from spec_platform import run_model


def observers():
    lib = ctypes.CDLL(str(here / "observer.so"))
    u64 = ctypes.c_uint64
    arr = ctypes.POINTER(u64)
    lib.install_heldout_observer.argtypes = [
        ctypes.c_char_p,
        arr,
        ctypes.c_size_t,
        u64,
        u64,
        u64,
    ]
    lib.install_provenance.argtypes = [
        ctypes.c_char_p,
        arr,
        u64,
        u64,
        u64,
        u64,
    ]
    for fn in ["flush_heldout_observer", "flush_provenance"]:
        getattr(lib, fn).argtypes = []
    syms = json.loads((case / "markers.json").read_text())
    bounds = json.loads((case.parent / "roi-boundaries.json").read_text())
    binary = Path(sys.argv[sys.argv.index("-d") - 1])
    table = subprocess.check_output(
        ["riscv64-linux-gnu-nm", "-n", str(binary)], text=True
    )
    (frame,) = (
        int(line.split()[0], 16)
        for line in table.splitlines()
        if line.endswith(" __dasics_context_base")
    )
    boundary = syms["heldout_mb_boundary"]
    pcs = sorted(
        {
            v
            for k, v in syms.items()
            if not k.startswith("__") and v != boundary
        }
    )
    gates = [
        syms.get(f"{k}_{s}", 0)
        for k in ("setup", "chroma")
        for s in ("gate", "proreg_g", "leave", "gate_ret")
    ]
    mkinst, run = m5.instantiate, m5.simulate

    def attach(*a, **kw):
        ret = mkinst(*a, **kw)
        out = Path(m5.options.outdir)
        tail = (boundary, bounds["begin_visit"], bounds["end_visit"])
        rc = lib.install_heldout_observer(
            bytes(out / "roi-retire.csv"),
            (u64 * len(pcs))(*pcs),
            len(pcs),
            *tail,
        )
        if rc:
            raise RuntimeError(f"Cannot attach retirement listener: {rc}")
        rc = lib.install_provenance(
            bytes(out / "provenance.csv"), (u64 * 8)(*gates), frame, *tail
        )
        if rc:
            raise RuntimeError(f"Cannot attach provenance listener: {rc}")
        return ret

    def finish(*a, **kw):
        ret = run(*a, **kw)
        if lib.flush_heldout_observer() or lib.flush_provenance():
            raise RuntimeError("Incomplete commit observation")
        return ret

    m5.instantiate, m5.simulate = attach, finish


if __name__ == "__m5_main__":
    observers()
    cpu = dict(
        PROFILE["cpu"],
        dasicsSaveProbe=case.name != "sw",
        dasicsNumBorrowCandidates=31,
        dasicsIntLoanBudget=int(os.environ["DASICS_BUDGET"]),
    )
    run_model(dict(PROFILE, cpu=cpu), dasics_init=True)
