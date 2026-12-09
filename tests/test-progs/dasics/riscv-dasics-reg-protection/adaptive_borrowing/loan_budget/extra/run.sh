#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
if [[ $# != 1 || $1 == .* || $1 == */* || -z $1 ]]; then
    echo "Usage: $0 NEW_BATCH_NAME" >&2
    exit 2
fi
src=$(cd -- "$(dirname -- "$0")" && pwd)
suite=$(cd -- "$src/../../.." && pwd)
export GEM5_REPO_DIR
GEM5_REPO_DIR=$(git -C "$suite" rev-parse --show-toplevel)
export DASICS_LOAN_BUDGET_BATCH DASICS_REAL_BATCH V5_SPEC_ROOT
DASICS_LOAN_BUDGET_BATCH=$(realpath -e -- "${DASICS_LOAN_BUDGET_BATCH:?}")
DASICS_REAL_BATCH=$(realpath -e -- "${DASICS_REAL_BATCH:?}")
V5_SPEC_ROOT=$(realpath -e -- "${V5_SPEC_ROOT:-$GEM5_REPO_DIR/tests/test-progs/spec}")
export PYTHONDONTWRITEBYTECODE=1
batch="$suite/build/runs/$1"
mkdir -p -- "$suite/build/runs"
mkdir -- "$batch"
cp -R -- "$src/common" "$src/dist" "$src/mainsort" "$src/combine.py" "$batch/"
run_family() {
    local family=$1
    bash "$batch/$family/run.sh" prepare &&
        bash "$batch/$family/run.sh" run &&
        bash "$batch/$family/run.sh" check || return 1
    if [[ $family == mainsort ]]; then
        bash "$batch/mainsort/check-historical-sw.sh"
    fi
}
exec > >(tee "$batch/run.log") 2>&1
trap 'status=$?; echo "End $(date -Is) exit=$status"' EXIT
echo "Start $(date -Is)"
bash "$batch/common/build.sh"
run_family dist >"$batch/dist.log" 2>&1 &
dist_pid=$!
run_family mainsort >"$batch/mainsort.log" 2>&1 &
sort_pid=$!
result=0
wait "$dist_pid" || result=1
wait "$sort_pid" || result=1
if (( result != 0 )); then
    exit "$result"
fi
python3 "$batch/combine.py" "$batch"
