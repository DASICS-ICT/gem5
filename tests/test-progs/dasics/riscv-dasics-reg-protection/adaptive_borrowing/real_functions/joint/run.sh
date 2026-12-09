#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
src=$(cd -- "$(dirname -- "$0")" && pwd)
export GEM5_REPO_DIR
GEM5_REPO_DIR=$(git -C "$src" rev-parse --show-toplevel)
batch=$(realpath -e -- "${1:?Usage: run.sh BATCH [qemu|gem5|check|all]}")
mode=${2:-all}
if [[ $mode != all && $mode != qemu && $mode != gem5 && $mode != check ]]; then
    echo "Unknown mode: $mode" >&2
    exit 2
fi
if [[ $mode == qemu || $mode == all ]]; then
    python3 -B "$src/run.py" "$batch" qemu
    python3 -B "$src/run.py" "$batch" plain
    python3 -B "$src/results.py" "$batch/reference/work" \
        "$batch/plain/work" --out "$batch/plain"
fi
if [[ $mode == gem5 || $mode == all ]]; then
    build="$GEM5_REPO_DIR/build/RISCV_DASICS"
    cd "$GEM5_REPO_DIR"
    read -ra pyincludes <<< "$(/usr/bin/python3-config --includes)"
    g++ -O2 -fPIC -shared -std=c++20 -DTRACING_ON=1 \
        "-I$build" -Isrc -Iext -Iext/pybind11/include -Iext/softfloat \
        -Iext/fputils/include "${pyincludes[@]}" "$src/observer.cc" \
        -o "$batch/observer.so"
    python3 -B "$src/run.py" "$batch" gem5
fi
if [[ $mode == check || $mode == all ]]; then
    python3 -B "$src/results.py" "$batch/reference/work" \
        "$batch/hardware/work" --out "$batch"
    python3 -B "$src/check_gates.py" "$batch"
fi
