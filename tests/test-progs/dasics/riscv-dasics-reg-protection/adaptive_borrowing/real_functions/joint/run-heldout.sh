#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
src=$(cd -- "$(dirname -- "$0")" && pwd)
export GEM5_REPO_DIR
GEM5_REPO_DIR=$(git -C "$src" rev-parse --show-toplevel)
batch=$(realpath -e -- "${1:?Usage: run-heldout.sh BATCH [qemu|gem5|check|all]}")
mode=${2:-all}
if [[ $mode != all && $mode != qemu && $mode != gem5 && $mode != check ]]; then
    echo "Unknown mode: $mode" >&2
    exit 2
fi
cd "$GEM5_REPO_DIR"
run_group() {
    local pids=() child status=0 policy
    for policy in "$@"; do
        python3 -B "$src/heldout_run.py" "$batch" "$policy" & pids+=($!)
    done
    for child in "${pids[@]}"; do wait "$child" || status=1; done
    return "$status"
}
if [[ $mode == qemu || $mode == all ]]; then
    if [[ ! -e $batch/heldout-qemu.so || $src/heldout-qemu.c -nt $batch/heldout-qemu.so ]]; then
        read -ra cflags <<< "$(pkg-config --cflags glib-2.0)"
        cc -fPIC -shared -O2 "${cflags[@]}" "$src/heldout-qemu.c" -o "$batch/heldout-qemu.so"
    fi
    run_group ref plain
    python3 -B "$src/heldout_run.py" "$batch" check-reference
fi
if [[ $mode == gem5 || $mode == all ]]; then
    test -r "$batch/roi-boundaries.json"
    build="$GEM5_REPO_DIR/build/RISCV_DASICS"
    if [[ ! -e $batch/heldout-observer.so || $src/heldout-observer.cc -nt $batch/heldout-observer.so ]]; then
        read -ra pyincludes <<< "$(/usr/bin/python3-config --includes)"
        g++ -O2 -fPIC -shared -std=c++20 -DTRACING_ON=1 -I"$build" -Isrc \
            -Iext -Iext/pybind11/include -Iext/softfloat -Iext/fputils/include \
            "${pyincludes[@]}" "$src/heldout-observer.cc" -o "$batch/heldout-observer.so"
    fi
    run_group sw off immediate auto per-function
fi
if [[ $mode == check || $mode == all ]]; then
    python3 -B "$src/heldout_check.py" "$batch"
fi
