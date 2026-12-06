#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
batch=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$batch" rev-parse --show-toplevel)
tag=dasics-proreg-v1.2
if [[ -n ${V5_GEM5_OLD:-} ]]; then
    oldbin=$(realpath -e -- "$V5_GEM5_OLD")
else
    snapshot="$batch/v1.2"
    mkdir "$snapshot"
    git -C "$repo" archive "$tag" | tar -x -C "$snapshot"
    # SCons checks dependency signatures before reusing objects in the copy.
    obj=build/RISCV_DASICS
    mkdir -p "$snapshot/$obj"
    rsync -a --exclude=/gem5.opt "$repo/$obj/" "$snapshot/$obj/"
    make -C "$snapshot" riscv-dasics LOG_DIR="$batch/old-build-logs"
    oldbin="$snapshot/$obj/gem5.opt"
fi
test -x "$oldbin"
"$oldbin" --outdir="$batch/old-selftest" -c \
    'from m5.objects import RiscvO3CPU; assert "dasicsSaveProbe" not in RiscvO3CPU._params and "dasicsNumBorrowCandidates" not in RiscvO3CPU._params'
git -C "$repo" rev-parse "$tag^{commit}" > "$batch/old-source-commit"
ln -s -- "$oldbin" "$batch/old-gem5.opt"
