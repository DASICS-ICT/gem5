#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail

src=$(cd -- "$(dirname -- "$0")" && pwd)
if [[ $# != 1 || ! $1 =~ ^[[:alnum:]][[:alnum:]_.-]*$ ]]; then
    echo "Usage: bash $0 NEW_BATCH_NAME" >&2
    exit 2
fi
export GEM5_REPO_DIR
GEM5_REPO_DIR=$(git -C "$src" rev-parse --show-toplevel)
export V5_SPEC_ROOT
V5_SPEC_ROOT=$(realpath -e -- "${V5_SPEC_ROOT:-$GEM5_REPO_DIR/tests/test-progs/spec}")
export DASICS_ADAPTIVE_BATCH
DASICS_ADAPTIVE_BATCH=$(realpath -e -- "${DASICS_ADAPTIVE_BATCH:?Set to the model produced by adaptive_borrowing/policy/run.sh}")
for required in adaptive-source/build/RISCV_DASICS/gem5.opt config.py prefix_probe.py libprefix_observer.so verify-adaptive.py; do
    test -r "$DASICS_ADAPTIVE_BATCH/$required" || { echo "Missing $DASICS_ADAPTIVE_BATCH/$required" >&2; exit 1; }
done
for app in bzip2 h264ref; do
    test -d "$V5_SPEC_ROOT/riscv-$app/build/objects/src" || { echo "Missing ordinary RV64 build for $app" >&2; exit 1; }
done

runs=$(dirname "$(dirname "$src")")/build/runs
mkdir -p -- "$runs"
export ADAPTIVE_BATCH="$runs/$1"
mkdir -- "$ADAPTIVE_BATCH"
cp -R -- "$src"/{common,setup,chroma,fallback,compare.py} "$ADAPTIVE_BATCH/"
export PYTHONDONTWRITEBYTECODE=1
cd "$ADAPTIVE_BATCH"

exec > >(tee verify.log) 2>&1
record_exit() {
    rc=$?
    printf 'Finished %s exit=%d\n' "$(date -Is)" "$rc"
    printf '%d\n' "$rc" > final.exit
}
trap record_exit EXIT
printf 'Started %s on %s\n' "$(date -Is)" "$(hostname)"

wait_for_jobs() {
    local failed=0 job
    for job in "$@"; do
        wait "$job" || failed=1
    done
    return "$failed"
}

run_case() (
    cd "$1"
    case "$1" in
        setup)
            python3 build.py
            python3 run_setup.py reference
            command=(python3 run_setup.py)
            ;;
        chroma)
            bash prepare.sh
            command=(bash run-policy.sh)
            ;;
        fallback)
            bash build.sh
            bash capture.sh
            command=(bash run-mode.sh)
            ;;
    esac
    jobs=()
    for policy in sw off 0 1 adaptive; do
        "${command[@]}" "$policy" > "policy-$policy.log" 2>&1 & jobs+=("$!")
    done
    wait_for_jobs "${jobs[@]}"
    case "$1" in
        setup) python3 compare.py ;;
        fallback) python3 summarize.py ;;
    esac
)

jobs=()
for workload in setup chroma fallback; do
    run_case "$workload" > "$workload/run.log" 2>&1 & jobs+=("$!")
done
wait_for_jobs "${jobs[@]}"
python3 compare.py --batch "$ADAPTIVE_BATCH"
