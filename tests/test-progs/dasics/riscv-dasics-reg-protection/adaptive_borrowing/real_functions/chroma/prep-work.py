# SPDX-License-Identifier: BSD-3-Clause
"""Prepare the official Foreman test input for each independent guest."""

import os
import sys
from pathlib import Path

repo = Path(os.environ["GEM5_REPO_DIR"])
app = Path(os.environ["V5_SPEC_ROOT"]) / "riscv-h264ref"
sys.path.insert(0, str(repo / "tests/test-progs/spec"))
import run

for label in sys.argv[1:]:
    run.prepare_workdir(
        app, "test", Path(__file__).resolve().parent / label / "work", None
    )
