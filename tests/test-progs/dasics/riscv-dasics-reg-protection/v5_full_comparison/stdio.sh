#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
batch=$(cd "$(dirname "$0")" && pwd)
family=$(cd "$batch/../../../.." && pwd)
mkdir -p "$batch/stdio"
(
    flock 9
    make -j6 -C "$family/riscv-dasics-printf" full
    make -j6 -C "$family/riscv-dasics-memcpy" all
) 9>"$batch/stdio/build.lock"
case "${1:-}" in
    current) variants=(new-sw new-off new-on) ;;
    old) variants=(old-sw old-hw) ;;
    *) echo "Usage: $0 current|old" >&2; exit 2 ;;
esac
pids=()
for variant in "${variants[@]}"; do
    python3 -B "$batch/stdio.py" "$variant" > "$batch/stdio/$variant.log" 2>&1 &
    pids+=("$!")
done
rc=0
for pid in "${pids[@]}"; do wait "$pid" || rc=$?; done
exit "$rc"
