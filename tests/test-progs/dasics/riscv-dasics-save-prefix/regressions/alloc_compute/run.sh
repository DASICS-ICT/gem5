#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
suite=$(cd "$here/../.." && pwd)
repo=$(cd "$suite/../../../.." && pwd)
common="$suite/../riscv-dasics-reg-protection/src"
out=${1:?Usage: run.sh OUTPUT [GEM5]}
gem=${2:-"$repo/build/RISCV_DASICS/gem5.opt"}
mkdir "$out"

run_case() {
    local name=$1 dir="$out/$1"
    mkdir "$dir"
    riscv64-linux-gnu-gcc -march=rv64imafdc_zicsr -mabi=lp64d -nostdlib \
        -nostartfiles -no-pie -static -Wl,--build-id=none -I"$common" \
        "-Wl,-T,$common/link.ld" "-DTEST_${name^^}" "$here/compute.S" \
        -o "$dir/guest.elf"
    riscv64-linux-gnu-nm --defined-only "$dir/guest.elf" > "$dir/symbols"
    riscv64-linux-gnu-objdump -d "$dir/guest.elf" > "$dir/guest.asm"
    timeout 120 "$gem" --listener-mode=off --outdir="$dir" \
        --debug-flags=O3RegPressure,IQ,IEW,LSQUnit,ROB \
        --debug-file=events.gz "$suite/src/config.py" "$dir/guest.elf" \
        > "$dir/run.log" 2>&1
    python3 -B "$here/check.py" "$dir"
}

pids=()
for op in mul mulw divw remw fcvt feq fclass fmv; do
    run_case "$op" &
    pids+=("$!")
done
status=0
for pid in "${pids[@]}"; do
    wait "$pid" || status=1
done
exit "$status"
