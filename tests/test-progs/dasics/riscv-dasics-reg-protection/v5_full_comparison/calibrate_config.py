# SPDX-License-Identifier: BSD-3-Clause
import sys
from pathlib import Path
from runpy import run_path

batch = Path(__file__).resolve().parent
sys.path.insert(0, str(batch))
from prefix_probe import enable_prefix_probes

enable_prefix_probes()
config = batch.parents[3] / "riscv-dasics-save-prefix/src/config.py"
run_path(str(config), run_name="__m5_main__")
