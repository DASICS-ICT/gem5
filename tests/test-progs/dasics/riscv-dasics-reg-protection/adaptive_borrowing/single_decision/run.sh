#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail

src=$(cd -- "$(dirname -- "$0")" && pwd)
if [[ $# != 1 || ! $1 =~ ^[[:alnum:]][[:alnum:]_.-]*$ ]]; then
    echo "Usage: bash $0 NEW_BATCH_NAME" >&2
    exit 2
fi
repo=$(git -C "$src" rev-parse --show-toplevel)
parent=$(realpath -e -- "${DASICS_ADAPTIVE_BATCH:?Set to the completed adaptive policy build}")
reference=$(realpath -e -- "${DASICS_BORROWERS_BATCH:?Set to the matching real_functions run}")
export V5_SPEC_ROOT
V5_SPEC_ROOT=$(realpath -e -- "${V5_SPEC_ROOT:-$repo/tests/test-progs/spec}")
export PYTHONDONTWRITEBYTECODE=1
for file in config.py prefix_probe.py libprefix_observer.so verify-adaptive.py; do
    test -r "$parent/$file" || { echo "Missing $parent/$file" >&2; exit 1; }
done
old="$parent/adaptive-source"
variant=build/RISCV_DASICS
test -x "$old/$variant/gem5.opt"
test -r "$V5_SPEC_ROOT/riscv-h264ref/data/test/input/foreman_test_encoder_baseline.cfg"
runs="$(dirname "$(dirname "$src")")/build/runs"
mkdir -p -- "$runs"
batch="$runs/$1"
mkdir -- "$batch"
cd -- "$batch"
exec > >(tee verify.log) 2>&1
finish() {
    local rc=$?
    printf 'Finished %s exit=%d\n' "$(date -Is)" "$rc"
    printf '%d\n' "$rc" > final.exit
}
trap finish EXIT
printf 'Started %s on %s\n' "$(date -Is)" "$(hostname)"
python3 -B "$src/prepare_targets.py" "$reference" "$batch/targets.csv"

# Preserve the original fixed-zero pipeline and use matching generated headers.
# The original tree and executable remain available to run the paired reference.
mkdir adaptive-source
rsync -a --exclude="/$variant/gem5.opt" "$old/" adaptive-source/
patch -d adaptive-source --batch --fuzz=0 -p1 < "$src/owner.patch"
cp -- "$src/single_borrow_probe.hh" adaptive-source/src/cpu/o3/
cp -- "$parent"/{config.py,prefix_probe.py,libprefix_observer.so,verify-adaptive.py} .
make -C adaptive-source riscv-dasics LOG_DIR="$batch/build-logs"
test -x "adaptive-source/$variant/gem5.opt"
python3 -B "$src/run_jobs.py" "$batch" "$reference"
python3 -B "$src/summarize.py" --batch "$batch" --reference "$reference"
