#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
src=$(cd -- "$(dirname -- "$0")" && pwd)
name=${1:-}
if [[ $# != 1 || ! $name =~ ^[[:alnum:]][[:alnum:]_.-]*$ ]]; then
    echo "Usage: bash $0 NEW_BATCH_NAME" >&2
    exit 2
fi
repo=$(git -C "$src" rev-parse --show-toplevel)
V5_SPEC_ROOT=$(realpath -- "${V5_SPEC_ROOT:-$repo/tests/test-progs/spec}")
export V5_SPEC_ROOT
if [[ -n ${V5_GEM5_OLD:-} ]]; then
    V5_GEM5_OLD=$(realpath -e -- "$V5_GEM5_OLD")
    export V5_GEM5_OLD
    test -x "$V5_GEM5_OLD"
fi
for input in V5_PREFIX_REFERENCE V5_SOPLEX_TOKEN_REFERENCE V5_BWAVES_REFERENCE; do
    if [[ -n ${!input:-} ]]; then
        value=$(realpath -e -- "${!input}")
        export "$input=$value"
    fi
done
test -x "$repo/build/RISCV_DASICS/gem5.opt" || {
    echo "Build the current simulator with make riscv-dasics first." >&2
    exit 1
}
runs=$(dirname "$src")/build/runs
mkdir -p -- "$runs"
batch="$runs/$name"
mkdir -- "$batch"
cp -- "$src"/*.py "$src"/*.cc "$src"/*.sh "$batch/"
cd "$batch"
export PYTHONDONTWRITEBYTECODE=1
exec > >(tee verify.log) 2>&1
finish() {
    local rc=$?
    printf 'Finished %s exit=%d\n' "$(date -Iseconds)" "$rc"
    printf '%d\n' "$rc" > final.exit
}
trap finish EXIT
printf 'Started %s on %s\n' "$(date -Iseconds)" "$(hostname)"
git -C "$repo" log -1 --format='%H %s' > current-version.txt
bash build-prefix-probe.sh
if [[ -n ${V5_PREFIX_REFERENCE:-} ]]; then
    bash calibrate-probe.sh "$V5_PREFIX_REFERENCE"
fi
run_suites() {
    local era=$1 suite pid rc=0
    local -a jobs=()
    for suite in stdio spec-a spec-b; do
        bash "$suite.sh" "$era" > "$suite-$era.log" 2>&1 &
        jobs+=($!)
    done
    for pid in "${jobs[@]}"; do wait "$pid" || rc=1; done
    return "$rc"
}
run_suites current & current_jobs=$!
(
    bash build-old.sh > build-old.log 2>&1 || exit $?
    run_suites old
) & old_jobs=$!
rc=0
wait "$current_jobs" || rc=1
wait "$old_jobs" || rc=1
if [[ $rc != 0 ]]; then
    echo "A build or measurement failed. See the per-suite logs in $batch." >&2
    exit "$rc"
fi
python3 -B summarize_stdio.py
python3 -B spec_a_compare.py all
python3 -B combined.py
python3 -B compare_spec_windows.py
