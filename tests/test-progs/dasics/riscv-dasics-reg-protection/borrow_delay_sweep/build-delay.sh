#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
batch=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$batch" rev-parse --show-toplevel)
case_dir="$repo/tests/test-progs/dasics/riscv-dasics-reg-protection"
snapshot="$batch/delay-source"
variant=build/RISCV_DASICS
mkdir -- "$snapshot"
git -C "$repo" archive HEAD | tar -x -C "$snapshot"
git -C "$repo" rev-parse HEAD > "$batch/base-commit.txt"
patch -d "$snapshot" --batch --fuzz=0 -p1 < "$batch/borrow-delay.patch"
mkdir -p "$snapshot/$variant"
# Reuse the per-variant SCons dependency signatures. Always relink the binary.
rsync -a --exclude=/gem5.opt "$repo/$variant/" "$snapshot/$variant/"
make -C "$snapshot" riscv-dasics LOG_DIR="$batch/build-logs"
test -x "$snapshot/$variant/gem5.opt"

# The trace ABI and generated parameter headers must match this build.
cp "$case_dir/v5_full_comparison/prefix_probe.py" \
    "$case_dir/real_spec_borrowing/pressure_config.py" "$batch/"
read -ra pyincludes <<< "$(/usr/bin/python3-config --includes)"
cd "$snapshot"
g++ -O2 -fPIC -std=c++20 -shared -DTRACING_ON=1 \
    -Isrc -I"$variant" -Iext -Iext/softfloat -Iext/fputils/include \
    "${pyincludes[@]}" -Iext/pybind11/include \
    "$case_dir/v5_full_comparison/prefix_probe.cc" \
    "$case_dir/real_spec_borrowing/borrower_observer.cc" \
    -o "$batch/libprefix_observer.so"
