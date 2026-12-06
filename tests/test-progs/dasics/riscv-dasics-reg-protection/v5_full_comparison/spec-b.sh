#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
batch=$(cd "$(dirname "$0")" && pwd)
repo=$(git -C "$batch" rev-parse --show-toplevel)
case_dir="$repo/tests/test-progs/spec/riscv-bwaves"
ordinary="${V5_SPEC_ROOT:-$repo/tests/test-progs/spec}/riscv-bwaves"
out="$batch/bwaves"
export PYTHONDONTWRITEBYTECODE=1 LC_ALL=C
case "${1:?expected current or old}" in
    old) labels=(old-sw old-hw) ;;
    current) labels=(new-sw new-off new-on) ;;
    *) exit 2 ;;
esac
mkdir -p "$out"
(
    flock -x 9
    if [[ -z ${V5_BWAVES_REFERENCE:-} && ! -f "$out/reference.ready" ]]; then
        python3 -B "$case_dir/protected/ordinary.py" \
            --ordinary-case "$ordinary" --batch "$batch/references/bwaves"
        touch "$out/reference.ready"
    fi
    make -j6 -C "$case_dir/protected" "ORDINARY_CASE=$ordinary" "OUT=$out/elfs"
) 9>"$out/build.lock"
pids=()
for label in "${labels[@]}"; do
    python3 -B "$batch/bwaves_trial.py" "$repo" "$label" > "$out/$label.log" 2>&1 &
    pids+=("$!")
done
rc=0
for j in "${!pids[@]}"; do
    wait "${pids[$j]}" || rc=1
    tail -n 6 "$out/${labels[$j]}.log"
done
((rc == 0))
python3 -B "$batch/bwaves_trial.py" "$repo" "compare-$1"
(
    flock -x 9
    if [[ -f "$out/current/summary.json" && -f "$out/old/summary.json" && ! -f "$out/all-summary.json" ]]; then
        python3 -B "$batch/bwaves_trial.py" "$repo" compare-all
    fi
) 9>"$out/compare.lock"
