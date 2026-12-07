#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd -- "$(dirname -- "$0")"
export PYTHONDONTWRITEBYTECODE=1
run_inputs() {
    local dataset policy i rc=0
    local -a pids=() names=()
    for dataset in program dryer; do
        for policy in "$@"; do
            names+=("$dataset-$policy")
            python3 -B run-mainsort.py "$dataset" "$policy" \
                > "$dataset-$policy.log" 2>&1 &
            pids+=($!)
        done
    done
    for i in "${!pids[@]}"; do
        if ! wait "${pids[$i]}"; then
            tail -n 16 "${names[$i]}.log" >&2
            rc=1
        fi
    done
    return "$rc"
}
run_inputs off 0
run_inputs 1 2 3 4 5 6 7 8
python3 -B analyze-mainsort.py
