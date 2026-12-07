#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
src=$(cd -- "$(dirname -- "$0")" && pwd)
if [[ $# != 1 || ! $1 =~ ^[[:alnum:]][[:alnum:]_.-]*$ ]]; then
    echo "Usage: $0 NEW_BATCH_NAME" >&2
    exit 2
fi
export GEM5_REPO_DIR
GEM5_REPO_DIR=$(git -C "$src" rev-parse --show-toplevel)
: "${DASICS_REAL_BATCH:?Set to the completed real_spec_borrowing run}"
: "${DASICS_ADAPTIVE_BATCH:?Set to the adaptive simulator batch}"
: "${DASICS_FUNCTION_DELAY_BATCH:=${DASICS_DELAY_BATCH:?Set to the completed fixed-wait run}}"
export DASICS_FUNCTION_DELAY_BATCH
export V5_SPEC_ROOT="${V5_SPEC_ROOT:-$GEM5_REPO_DIR/tests/test-progs/spec}"
test -x "$DASICS_ADAPTIVE_BATCH/adaptive-source/build/RISCV_DASICS/gem5.opt"
test -r "$DASICS_REAL_BATCH/h264-dist/ref/work/protected-dist-checks.csv"
test -r "$DASICS_FUNCTION_DELAY_BATCH/dct/1/result.json"
runs="$src/../../build/runs"
mkdir -p -- "$runs"
batch="$runs/$1"
mkdir -- "$batch"
batch=$(realpath "$batch")
exec > >(tee "$batch/verify.log") 2>&1
finish() {
    local rc=$?
    printf 'Finished %s exit=%d\n' "$(date -Is)" "$rc"
    printf '%d\n' "$rc" > "$batch/exit-code"
}
trap finish EXIT
printf 'Started %s on %s\n' "$(date -Is)" "$(hostname)"
pids=()
for function in dct dist; do
    for mode in 0 1 adaptive; do
        python3 -B "$src/run_case.py" "$batch" "$function" "$mode" \
            > "$batch/$function-$mode.log" 2>&1 &
        pids+=($!)
    done
done
rc=0
for pid in "${pids[@]}"; do
    wait "$pid" || rc=1
done
(( rc == 0 ))
python3 -B "$src/analyze.py" "$batch"
