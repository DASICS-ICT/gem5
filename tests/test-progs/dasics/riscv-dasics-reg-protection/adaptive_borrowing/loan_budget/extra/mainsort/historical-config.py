# SPDX-License-Identifier: BSD-3-Clause
"""Keep the target cwd fixed while isolating outputs from the primary run."""

import os
import runpy
from pathlib import Path

import m5
from m5.objects import (
    RedirectPath,
    Root,
)

here = Path(__file__).resolve().parent
original = m5.instantiate


def with_output_redirect(*args, **kwargs):
    system = Root.getInstance().system
    guest_path = os.environ["HISTORICAL_GUEST_WORK"]
    assert str(system.cpu.workload[0].cwd) == guest_path
    system.redirect_paths = [
        RedirectPath(
            app_path=guest_path + "/",
            host_paths=[os.environ["HISTORICAL_HOST_WORK"] + "/"],
        )
    ]
    return original(*args, **kwargs)


m5.instantiate = with_output_redirect
runpy.run_path(str(here.parent / "common/config.py"), run_name="__m5_main__")
