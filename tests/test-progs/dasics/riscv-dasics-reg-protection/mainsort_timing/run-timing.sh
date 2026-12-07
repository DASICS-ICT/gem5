#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
batch=$(cd -- "$(dirname -- "$0")" && pwd)
cd "$batch"
repo=$(git rev-parse --show-toplevel)
: "${DASICS_REAL_BATCH:?Set DASICS_REAL_BATCH to a completed real_spec_borrowing run}"
export DASICS_REAL_BATCH
DASICS_REAL_BATCH=$(realpath -e -- "$DASICS_REAL_BATCH")
export PYTHONDONTWRITEBYTECODE=1
test -s "$DASICS_REAL_BATCH/bzip-main-sort/retired-borrowers.csv"
observer="$batch/observer-source"
mkdir -- "$observer"
git -C "$repo" archive HEAD | tar -x -C "$observer"
python3 -B patch-observer.py "$observer"
variant=build/RISCV_DASICS
mkdir -p -- "$observer/$variant"
rsync -a --exclude=/gem5.opt "$repo/$variant/" "$observer/$variant/"
make -C "$observer" riscv-dasics LOG_DIR="$batch/observer-build-logs"
pids=()
for dataset in program dryer; do
    for mode in off on; do
        python3 -B run-timing.py "$dataset" "$mode" > "$dataset-$mode.log" 2>&1 &
        pids+=($!)
    done
done
rc=0
for pid in "${pids[@]}"; do wait "$pid" || rc=1; done
if ((rc)); then exit "$rc"; fi
python3 -B analyze-pairs.py
python3 -B analyze-software-gate.py
