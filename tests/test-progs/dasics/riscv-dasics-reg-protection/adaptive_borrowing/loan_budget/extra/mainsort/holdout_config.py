# SPDX-License-Identifier: BSD-3-Clause
"""Use the measured guest paths with private per-case host files."""

import os
import runpy
from pathlib import Path

import m5
from m5.objects import (
    RedirectPath,
    Root,
)

instantiate = m5.instantiate


def set_guest_paths(*args, **kwargs):
    system = Root.getInstance().system
    process = system.cpu.workload[0]
    host = os.environ["HOLDOUT_HOST_CWD"]
    if str(process.cwd) != host:
        raise ValueError("Unexpected initial host work directory")
    cwd = os.environ["HOLDOUT_GUEST_CWD"]
    process.cwd = cwd
    process.cmd = [os.environ["HOLDOUT_ARGV0"], *list(process.cmd)[1:]]
    system.redirect_paths = [
        RedirectPath(app_path=cwd + "/", host_paths=[host + "/"])
    ]
    return instantiate(*args, **kwargs)


m5.instantiate = set_guest_paths
runpy.run_path(
    str(Path(os.environ["HOLDOUT_COMMON"]) / "config.py"),
    run_name="__m5_main__",
)
