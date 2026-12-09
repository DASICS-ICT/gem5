#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
src=$(cd -- "$(dirname -- "$0")" && pwd)
batch=$(dirname "$src")
if [[ ! -e "$batch/model-copy.ready" ]]; then bash "$src/prepare.sh"; fi
cd "$batch/model"
if [[ ! -e "$batch/model-patched.ready" ]]; then
    patch --batch --fuzz=0 -p1 < "$src/budget.patch"
    cp -- "$src"/{budget_log,int_loan_budget}.hh src/cpu/o3/
    touch "$batch/model-patched.ready"
fi
make riscv-dasics LOG_DIR="$batch/build-logs"
test -x build/RISCV_DASICS/gem5.opt
