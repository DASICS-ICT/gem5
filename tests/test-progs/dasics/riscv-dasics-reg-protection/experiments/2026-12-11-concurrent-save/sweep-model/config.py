# SPDX-License-Identifier: BSD-3-Clause
"""gem5 SE configuration for one archived guest protocol."""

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

build = Path(os.environ["SWEEP_BUILD"])
case = Path(os.environ["SWEEP_CASE"])
sys.path[:0] = [
    str(build / "model/configs" / name) for name in ("dasics", "spec")
]
from riscv_dasics_o3_v5_full import PROFILE
from spec_platform import run_model

if __name__ == "__m5_main__":
    spec = json.loads((case / "case.json").read_text())
    instantiate, simulate = m5.instantiate, m5.simulate
    observer = ctypes.CDLL(str(build / "observer.so"))
    word, string = ctypes.c_uint64, ctypes.c_char_p
    observer.install_extra.argtypes = [
        string,
        ctypes.POINTER(word),
        ctypes.POINTER(string),
        ctypes.c_size_t,
    ]

    def attach(*args, **kwargs):
        system = Root.getInstance().system
        proc = system.cpu.workload[0]
        proc.cwd, proc.cmd, proc.env = spec["cwd"], spec["argv"], spec["env"]
        # SE resolves relative files through cwd. Huffman also opens an
        # absolute capture filename outside cwd, whose argv bytes must survive.
        paths = [(spec["cwd"], case / "work")]
        if spec["workload"].startswith("huff-"):
            paths.append((Path(spec["argv"][1]).parent, case / "capture"))
        system.redirect_paths = [
            RedirectPath(app_path=str(src) + "/", host_paths=[str(dst) + "/"])
            for src, dst in paths
        ]
        result = instantiate(*args, **kwargs)
        marks = spec["markers"]
        rc = observer.install_extra(
            bytes(case / "committed.csv"),
            (word * len(marks))(*marks.values()),
            (string * len(marks))(*(k.encode() for k in marks)),
            len(marks),
        )
        if rc:
            raise RuntimeError(f"Cannot attach Commit observer ({rc})")
        return result

    def flush(*args, **kwargs):
        result = simulate(*args, **kwargs)
        if observer.flush_extra():
            raise RuntimeError("Cannot flush retirement records")
        return result

    m5.instantiate, m5.simulate = attach, flush
    cpu = dict(
        PROFILE["cpu"],
        dasicsNumBorrowCandidates=31,
        dasicsSaveProbe=spec["policy"] not in ("off", "sw"),
    )
    run_model(dict(PROFILE, cpu=cpu), dasics_init=True)
