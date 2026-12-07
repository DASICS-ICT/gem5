#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
cd "$(dirname "$0")"
: "${DASICS_REAL_BATCH:?set DASICS_REAL_BATCH to a real_spec_borrowing run}"
mkdir buckets
pids=()
for mode in sw off on; do
    python3 -B buckets.py simulate "$mode" > "buckets/$mode.log" 2>&1 &
    pids+=($!)
done
rc=0
for pid in "${pids[@]}"; do wait "$pid" || rc=1; done
if ((rc)); then
    echo 'A mainSort bucket run failed. See buckets/{sw,off,on}.log.' >&2
    exit "$rc"
fi
python3 -B buckets.py analyze buckets
