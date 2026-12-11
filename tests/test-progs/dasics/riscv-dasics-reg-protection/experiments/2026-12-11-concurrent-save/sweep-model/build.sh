#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Build the measured simulator and its ABI-matched retirement observer.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
out=$(realpath -m -- "${1:?usage: bash build.sh NEW_DIRECTORY}")
mkdir -- "$out"
mkdir -- "$out/model"
git -C "$repo" archive 2514fa85bf | tar -x -C "$out/model"
cd -- "$out/model"
patch --batch --fuzz=0 -p1 -i "$here/measurement.patch"
suite=tests/test-progs/dasics/riscv-dasics-reg-protection
cp -- "$suite/adaptive_borrowing/loan_budget/model-src/budget_log.hh" src/cpu/o3/
make riscv-dasics LOG_DIR="$out/logs"
read -ra includes <<< "$(/usr/bin/python3-config --includes)"
g++ -O2 -fPIC -shared -std=c++20 -DTRACING_ON=1 -Isrc -Ibuild/RISCV_DASICS \
    -Iinclude -Iext -Iext/pybind11/include -Iext/softfloat -Iext/fputils/include \
    "${includes[@]}" "$suite/adaptive_borrowing/loan_budget/extra/common/observer.cc" -o "$out/observer.so"
