#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
ulimit -c 0
here=$(cd "$(dirname "$0")" && pwd)
src=$(cd "$here/../../src" && pwd)
common=$(cd "$src/../../riscv-dasics-reg-protection/src" && pwd)
repo=$(cd "$here/../../../../../.." && pwd)
gem5=${2:-"$repo/build/RISCV_DASICS/gem5.opt"}
cross=${CROSS_COMPILE:-riscv64-linux-gnu-}
mkdir -- "${1:?Usage: [LOAN_BASELINE=1] bash run.sh NEW_OUTPUT [GEM5]}"
out=$(cd "$1" && pwd)
export PYTHONDONTWRITEBYTECODE=1

run_case() {
    local op=$1 dir="$out/$1"
    mkdir "$dir"
    "${cross}gcc" -march=rv64gcv_zicsr -mabi=lp64d -nostdlib -nostartfiles \
        -static -no-pie -Wl,--build-id=none -I"$common" -DVECTOR_ABI=1 \
        -Wl,-T,"$common/link.ld" "-D${op^^}" "$here/guest.S" -o "$dir/guest.elf"
    "${cross}nm" --defined-only "$dir/guest.elf" > "$dir/symbols"
    "${cross}objdump" -d -M no-aliases "$dir/guest.elf" > "$dir/guest.asm"
    timeout 60 "$gem5" --listener-mode=off --outdir="$dir" \
        --debug-flags=O3RegPressure,IQ,IEW,LSQUnit,Commit,FreeList,ROB \
        --debug-start=8000000 --debug-file=events.gz \
        "$src/config.py" "$dir/guest.elf" > "$dir/guest.log" 2>&1
    python3 -B "$here/check.py" "$dir"
}

pids=()
for op in vsetvl vsetvli vsetivli; do
    run_case "$op" &
    pids+=("$!")
done
status=0
for pid in "${pids[@]}"; do
    wait "$pid" || status=1
done
exit "$status"
