#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail

if (( $# < 1 || $# > 2 )); then
    echo 'Usage: [LOAN_BASELINE=1] bash run.sh NEW_OUTDIR [GEM5]' >&2
    exit 2
fi
here=$(cd "$(dirname "$0")" && pwd)
suite=$(cd "$here/../.." && pwd)
repo=$(cd "$suite/../../../.." && pwd)
common="$suite/../riscv-dasics-reg-protection/src"
gem=${2:-"$repo/build/RISCV_DASICS/gem5.opt"}
cross=${CROSS_COMPILE:-riscv64-linux-gnu-}
export PYTHONDONTWRITEBYTECODE=1
ulimit -c 0
mkdir -- "$1"
out=$(cd "$1" && pwd)

run_case() {
    local name=$1 dir="$out/$1"
    mkdir "$dir"
    "${cross}gcc" -march=rv64imafdc_zicsr -mabi=lp64d -nostdlib \
        -nostartfiles -no-pie -static -Wl,--build-id=none -I"$common" \
        "-Wl,-T,$common/link.ld" "-DTEST_${name^^}" "$here/guest.S" \
        -o "$dir/guest.elf"
    "${cross}nm" --defined-only "$dir/guest.elf" > "$dir/symbols"
    "${cross}objdump" -d -M no-aliases "$dir/guest.elf" > "$dir/guest.asm"
    timeout 60 "$gem" --listener-mode=off --outdir="$dir" \
        --debug-flags=O3RegPressure,IQ,IEW,LSQUnit,Commit,ROB \
        --debug-start=8000000 --debug-file=events.gz \
        "$suite/src/config.py" "$dir/guest.elf" > "$dir/run.log" 2>&1
    python3 -B "$here/check.py" "$dir"
}

pids=()
for op in jal jalr cjalr; do
    run_case "$op" &
    pids+=("$!")
done
status=0
for pid in "${pids[@]}"; do
    wait "$pid" || status=1
done
exit "$status"
