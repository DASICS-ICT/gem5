# SPDX-License-Identifier: BSD-3-Clause
"""Run a zero-loan control with stable guest paths and two prefix listeners."""

import os
import sys
from pathlib import Path

import m5
from m5.objects import (
    RedirectPath,
    Root,
)

model = Path(__file__).resolve().parents[1] / "model"
sys.path[:0] = [
    os.environ["ZERO_PROBE"],
    str(model / "configs/spec"),
    str(model / "configs/dasics"),
]
from prefix_probe import enable_prefix_probes
from riscv_dasics_o3_v5_full import PROFILE
from spec_platform import run_model

enable_prefix_probes()
instantiate = m5.instantiate


def isolate_workdir(*args, **kwargs):
    system = Root.getInstance().system
    process = system.cpu.workload[0]
    host, guest = str(process.cwd), os.environ["ZERO_GUEST_CWD"]
    process.cwd = guest
    system.redirect_paths = [
        RedirectPath(app_path=guest + "/", host_paths=[host + "/"])
    ]
    return instantiate(*args, **kwargs)


m5.instantiate = isolate_workdir
cpu = dict(
    PROFILE["cpu"],
    dasicsSaveProbe=os.environ["ZERO_POLICY"] != "OFF",
    dasicsNumBorrowCandidates=31,
)
run_model(dict(PROFILE, cpu=cpu), dasics_init=True)
