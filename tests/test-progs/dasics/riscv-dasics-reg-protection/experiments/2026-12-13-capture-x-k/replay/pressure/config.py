# SPDX-License-Identifier: BSD-3-Clause
"""Run a single policy on the batch model with fixed guest-visible paths."""

import ctypes
import json
import os
import sys
from pathlib import Path

import m5
from m5.objects import (
    RedirectPath,
    Root,
)

here = Path(__file__).resolve().parent
case = Path(os.environ["REAL_CASE"]).resolve()
manifest = json.loads((case / "manifest.json").read_text())
repo = Path(os.environ["GEM5_REPO_DIR"])
sys.path[:0] = [str(repo / "configs/spec"), str(repo / "configs/dasics")]
from riscv_dasics_o3_v5_full import PROFILE
from spec_platform import run_model

enabled = manifest["version"] != "OFF"
assert enabled == (manifest["mode"] == "immediate")
assert all(os.environ[k] == v for k, v in manifest["xk_env"].items())
if manifest["workload"] == "chroma":
    assert manifest["body_range"] == [0xB7430, 0xB76E8]
    os.environ["TARGET_CHROMA"] = "1"
else:
    os.environ.pop("TARGET_CHROMA", None)
library = here / "profile.so"
os.environ["XK_BOUNDS"] = ",".join(map(str, manifest["body_range"]))
observer = ctypes.CDLL(str(library))
observer.install_extra.argtypes = [
    ctypes.c_char_p,
    ctypes.POINTER(ctypes.c_uint64),
    ctypes.POINTER(ctypes.c_char_p),
    ctypes.c_size_t,
]
observer.install_extra.restype = ctypes.c_int
observer.flush_extra.argtypes = []
observer.flush_extra.restype = ctypes.c_int
instantiate, simulate = m5.instantiate, m5.simulate


def guest_paths(*args, **kwargs):
    # Changing guest-visible argv[0] or cwd changes the SE stack layout.
    system = Root.getInstance().system
    proc = system.cpu.workload[0]
    assert str(proc.cwd) == manifest["guest_cwd"]
    proc.cmd = [manifest["argv0"], *list(proc.cmd)[1:]]
    system.redirect_paths = [
        RedirectPath(
            app_path=manifest["guest_cwd"] + "/",
            host_paths=[str(case / "work") + "/"],
        )
    ]
    result = instantiate(*args, **kwargs)
    labels = manifest["markers"]
    values = (ctypes.c_uint64 * len(labels))(*labels.values())
    names = (ctypes.c_char_p * len(labels))(*(key.encode() for key in labels))
    rc = observer.install_extra(
        bytes(case / "m5out/committed.csv"), values, names, len(labels)
    )
    if rc:
        raise RuntimeError(f"Cannot install {library}, rc={rc}")
    return result


def flush(*args, **kwargs):
    result = simulate(*args, **kwargs)
    rc = observer.flush_extra()
    if rc:
        raise RuntimeError(f"Cannot flush {library}, rc={rc}")
    return result


m5.instantiate, m5.simulate = guest_paths, flush
cpu = dict(
    PROFILE["cpu"],
    dasicsSaveProbe=enabled,
    dasicsNumBorrowCandidates=31,
)
run_model(dict(PROFILE, cpu=cpu), dasics_init=True)
