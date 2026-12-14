#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
export PYTHON_CONFIG=/usr/bin/python3-config
r=model/tests/test-progs/dasics/riscv-dasics-reg-protection/experiments/2026-12-13-scalar-capture/functional
python3 -B "$r/run.py" "$PWD/checks/functional"
python3 -B "$r/timelines.py" "$PWD/checks/functional" > "$PWD/checks/timelines.csv"
cmp "$r/registers.csv" "$PWD/checks/timelines.csv"
echo 'PASS all 63 scalar single-register timelines vs measured baseline'
