#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
export PYTHONDONTWRITEBYTECODE=1 LC_ALL=C
repo=$(git rev-parse --show-toplevel)
ordinary="${V5_SPEC_ROOT:-$repo/tests/test-progs/spec}/riscv-bzip2"
bash build.sh
mkdir -p dryer
pids=()
for dataset in program dryer; do
    dir=.
    if [[ $dataset == dryer ]]; then dir=dryer; fi
    python3 -B capture_call.py "$ordinary" "$dataset" > "$dir/capture.log" 2>&1 &
    pids+=($!)
    for mode in sw off on; do
        python3 -B run-main.py "$mode" "$dataset" > "$dir/$mode.log" 2>&1 &
        pids+=($!)
    done
done
rc=0
for pid in "${pids[@]}"; do wait "$pid" || rc=1; done
if ((rc)); then
    echo "A reference capture or simulation failed. See the per-input logs." >&2
    exit "$rc"
fi
for dataset in program dryer; do python3 -B compare-main.py "$dataset"; done
python3 -B compare-inputs.py
python3 -B analyze-borrow-cost.py
