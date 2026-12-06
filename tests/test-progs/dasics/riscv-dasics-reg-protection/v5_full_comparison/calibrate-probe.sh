#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
batch=$(cd "$(dirname "$0")" && pwd)
repo=$(git -C "$batch" rev-parse --show-toplevel)
reference=$(realpath -e -- "$1")
mkdir -p "$batch/probe-calibration"
for fp in 48 160; do
    out="$batch/probe-calibration/fp$fp"
    mkdir -p "$out"
    timeout 60s "$repo/build/RISCV_DASICS/gem5.opt" --listener-mode=off --outdir="$out" \
        "$batch/calibrate_config.py" --float-regs "$fp" "$reference/guest.elf" > "$out/run.log" 2>&1 || { cat "$out/run.log"; exit 1; }
done
python3 -B "$batch/check-prefix-calibration.py" "$batch/probe-calibration" "$reference"
