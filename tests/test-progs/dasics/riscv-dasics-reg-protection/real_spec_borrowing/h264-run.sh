#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
case "$1" in h264-dct|h264-dist) case_dir=$1 ;; *) exit 2 ;; esac
export PYTHONDONTWRITEBYTECODE=1
bash h264-build.sh "$case_dir"
run_group() {
    local mode pid rc=0
    local -a jobs=()
    for mode in "$@"; do
        python3 -B h264-run.py "$case_dir" "$mode" > "$case_dir/$mode.log" 2>&1 &
        jobs+=($!)
    done
    for pid in "${jobs[@]}"; do wait "$pid" || rc=1; done
    return "$rc"
}
run_group ref plain
checks="protected-${case_dir#h264-}-checks.csv"
cmp "$case_dir/ref/work/$checks" "$case_dir/plain/work/$checks"
run_group sw off on
python3 -B h264-compare.py "$case_dir"
python3 -B h264-phases.py "$case_dir"
