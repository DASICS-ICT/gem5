#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
ulimit -c 0
here=$(cd "$(dirname "$0")" && pwd)
src=$(cd "$here/../../src" && pwd)
common=$(cd "$src/../../riscv-dasics-reg-protection/src" && pwd)
repo=$(cd "$here/../../../../../.." && pwd)
gem=${2:-"$repo/build/RISCV_DASICS/gem5.opt"}
cross=${CROSS_COMPILE:-riscv64-linux-gnu-}
mkdir -- "${1:?Usage: bash run.sh NEW_OUTDIR [GEM5]}"
out=$(cd "$1" && pwd)

run_one() {
    local mode=$1 dir="$out/$1"
    mkdir "$dir"
    "${cross}gcc" -march=rv64imafdc_zicsr -mabi=lp64d -nostdlib \
        -nostartfiles -static -no-pie -Wl,--build-id=none -I"$common" \
        -Wl,-T,"$common/link.ld" "-D${mode^^}" "$here/guest.S" \
        -o "$dir/guest.elf"
    "${cross}nm" --defined-only "$dir/guest.elf" > "$dir/symbols"
    "${cross}objdump" -d -M no-aliases "$dir/guest.elf" > "$dir/guest.asm"
    local flags=O3RegPressure,O3RegProgress,IQ,IEW,LSQUnit,Commit,FreeList,ROB
    timeout 60s "$gem" --listener-mode=off --outdir="$dir" \
        --debug-flags="$flags" \
        --debug-start=8000000 --debug-file=events.gz \
        "$src/config.py" "$dir/guest.elf" > "$dir/guest.log" 2>&1
    python3 -B "$here/check.py" "$dir"
}

pids=()
for mode in before after denied; do
    run_one "$mode" &
    pids+=("$!")
done
rc=0
for pid in "${pids[@]}"; do
    wait "$pid" || rc=1
done
exit "$rc"
