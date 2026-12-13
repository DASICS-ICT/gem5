#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
here=$(cd -- "$(dirname "$0")" && pwd)
if [[ $here != */build/runs/* ]]; then
    echo "Copy replay/ to a fresh build/runs/<batch> first." >&2
    exit 1
fi
cd "$here"
[[ ! -e verify.log && ! -e exit-code ]] || exit 1
set -C
exec > >(tee -a "$here/verify.log") 2>&1
finish() {
    rc=$?
    printf 'Finish %s host=%s exit=%d\n' "$(date -Is)" "$(hostname)" "$rc"
    printf '%d\n' "$rc" > "$here/exit-code"
}
trap finish EXIT
printf 'Start %s host=%s pid=%s\n' "$(date -Is)" "$(hostname)" "$$"
python3 -B -u "$here/run.py"
