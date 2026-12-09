#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail

if [[ $# != 1 || ! $1 =~ ^[[:alnum:]][[:alnum:]_.-]*$ ]]; then
    echo "Usage: $0 NEW_BATCH_NAME" >&2
    exit 2
fi
: "${DASICS_HELDOUT_BATCH:?Set the completed Foreman five-policy held-out batch path}"
here=$(cd -- "$(dirname -- "$0")" && pwd)
suite=$(cd "$here/../.." && pwd)
export GEM5_REPO_DIR DASICS_HELDOUT_BATCH PYTHONDONTWRITEBYTECODE=1
GEM5_REPO_DIR=$(git -C "$suite" rev-parse --show-toplevel)
DASICS_HELDOUT_BATCH=$(realpath -e "$DASICS_HELDOUT_BATCH")
batch="$suite/build/runs/$1"
mkdir -p -- "$suite/build/runs"
mkdir -- "$batch"
exec > >(tee -a "$batch/verify.log") 2>&1
finish() {
    local rc=$?
    printf '%d\n' "$rc" > "$batch/driver.exit"
    printf '%s END rc=%d\n' "$(date -Is)" "$rc"
}
trap finish EXIT
printf '%s START %s\n' "$(date -Is)" "$(hostname)"
git -C "$GEM5_REPO_DIR" rev-parse HEAD > "$batch/source-commit.txt"
cp -R -- "$here/model-src" "$here/runner" "$here/analysis" "$here/observe" "$here/sanity" "$batch/"
python3 -B "$batch/runner/run.py" prepare --batch "$batch"
bash "$batch/model-src/build.sh"
bash "$batch/sanity/run.sh"
bash "$batch/observe/boundary-smoke.sh"
python3 -B "$batch/analysis/test_provenance.py"
python3 -B "$batch/runner/run.py" run --batch "$batch"
python3 -B "$batch/runner/run.py" baselines --batch "$batch"
python3 -B "$batch/analysis/verify.py" --batch "$batch"
