#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail

src=$(cd -- "$(dirname -- "$0")" && pwd)
if [[ $# != 1 || ! $1 =~ ^[[:alnum:]][[:alnum:]_.-]*$ ]]; then
    echo "Usage: bash $0 NEW_BATCH_NAME" >&2
    exit 2
fi
repo=$(git -C "$src" rev-parse --show-toplevel)
export DASICS_REAL_BATCH
DASICS_REAL_BATCH=$(realpath -e -- "${DASICS_REAL_BATCH:?Set to the completed real_spec_borrowing run}")
test -r "$DASICS_REAL_BATCH/bzip-main-sort/two-inputs.csv"
export V5_SPEC_ROOT
V5_SPEC_ROOT=$(realpath -e -- "${V5_SPEC_ROOT:-$repo/tests/test-progs/spec}")
export DASICS_V5_BATCH
DASICS_V5_BATCH=$(realpath -e -- "${DASICS_V5_BATCH:?Set to the completed v5_full_comparison run}")
test -r "$DASICS_V5_BATCH/spec-a/soplex/summary-all.json"

runs=$(dirname "$src")/build/runs
mkdir -p -- "$runs"
batch="$runs/$1"
mkdir -- "$batch"
cp -R -- "$src"/. "$batch"/
cd "$batch"
export PYTHONDONTWRITEBYTECODE=1
exec > >(tee verify.log) 2>&1
finish() {
    local rc=$?
    printf 'Finished %s exit=%d\n' "$(date -Is)" "$rc"
    printf '%d\n' "$rc" > final.exit
}
trap finish EXIT
printf 'Started %s on %s\n' "$(date -Is)" "$(hostname)"
git -C "$repo" rev-parse HEAD > source-commit.txt
bash build-delay.sh
bash run-mainsort.sh
bash run-functions.sh
python3 -B analyze-functions.py
