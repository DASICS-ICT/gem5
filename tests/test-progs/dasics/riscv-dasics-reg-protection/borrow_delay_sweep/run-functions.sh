#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd -- "$(dirname -- "$0")"
export PYTHONDONTWRITEBYTECODE=1
: "${DASICS_REAL_BATCH:?expected the real_spec_borrowing batch}"
: "${DASICS_V5_BATCH:?expected the v5_full_comparison batch}"
jobs=${DASICS_JOBS:-$(nproc)}
bash huff-prepare.sh
run_case() {
    local workload=$1 policy=$2
    local -a cmd
    case "$workload" in
        dct|dist) cmd=(h264.py "$workload") ;;
        huff-program|huff-dryer) cmd=(huff.py "$workload") ;;
        strtok) cmd=(strtok.py) ;;
        *) return 2 ;;
    esac
    python3 -B "${cmd[@]}" "$policy" > "$workload-$policy.log" 2>&1
}
export -f run_case
run_matrix() {
    local workload policy
    for workload in dct dist huff-program huff-dryer strtok; do
        for policy in "$@"; do
            printf '%s %s\n' "$workload" "$policy"
        done
    done | xargs -n2 -P "$jobs" bash -c 'run_case "$@"' _
}
run_matrix sw off 0
run_matrix 1 2 3 4 5 6 7 8
python3 -B gate-costs.py
