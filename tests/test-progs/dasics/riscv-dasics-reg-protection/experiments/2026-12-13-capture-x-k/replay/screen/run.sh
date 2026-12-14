#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
export V5_SPEC_ROOT="${V5_SPEC_ROOT:?Set the absolute SPEC root}"
export NATIVE_SCREEN_TIMEOUT=10800s
run_case() {
    local name=$1 ticks=$2 rc=0
    echo "start $(date -Is) $name ticks=$ticks"
    python3 -B native-screen-run.py "$name" 01 "$ticks" || rc=$?
    if (( !rc )); then
        python3 -B native-screen-report.py "$name-01" || rc=$?
    fi
    echo "end $(date -Is) $name rc=$rc"
    echo "$rc" > "$name.exit"
    return "$rc"
}
pids=()
for name in "$@"; do
    ticks=60000000000
    if [[ $name == zeusmp ]]; then ticks=367479309500; fi
    run_case "$name" "$ticks" > "$name.log" 2>&1 &
    pids+=("$!")
    echo "start $name $(date -Is) pid=$!"
done
rc=0
for pid in "${pids[@]}"; do wait "$pid" || rc=1; done
for name in "$@"; do tail -n 1 "$name.log"; done
exit "$rc"
