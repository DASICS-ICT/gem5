#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
export TZ=Asia/Shanghai PYTHONDONTWRITEBYTECODE=1 PYTHONOPTIMIZE=0
ulimit -c 0
label=$1
shift
set -C
exec > "logs/$label.log" 2>&1
finish() {
    rc=$?
    echo "Finish $(date -Is) host=$(hostname) rc=$rc"
    echo "$rc" > "logs/$label.exit"
}
trap finish EXIT
echo "Start $(date -Is) host=$(hostname) pid=$$"
printf 'command '; printf '%q ' "$@"; echo
"$@"
