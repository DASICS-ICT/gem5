#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
ulimit -c 0
here=$(cd "$(dirname "$0")" && pwd)
suite=$(cd "$here/../.." && pwd)
common="$suite/../riscv-dasics-reg-protection/src"
gem5=${2:-"$suite/../../../../build/RISCV_DASICS/gem5.opt"}
mkdir -- "${1:?Usage: run.sh NEW_OUTPUT [GEM5]}"
out=$(cd "$1" && pwd)
cross=${CROSS_COMPILE:-riscv64-linux-gnu-}

run_case() {
    local op=$1 dir="$out/$1" config="$suite/src/config.py"
    local -a flags=(-march=rv64imafdc_zicsr)
    if [[ $op == v* ]]; then
        flags=(-march=rv64gcv_zicsr -DVECTOR_ABI=1)
    fi
    if [[ $op == vector ]]; then
        config="$here/vector.py"
    fi
    mkdir "$dir"
    "${cross}gcc" "${flags[@]}" -mabi=lp64d -nostdlib -nostartfiles \
        -no-pie -static -Wl,--build-id=none -I"$common" \
        "-Wl,-T,$common/link.ld" "-DTEST_${op^^}" "$here/guest.S" \
        -o "$dir/guest.elf"
    "${cross}nm" --defined-only "$dir/guest.elf" > "$dir/symbols"
    "${cross}objdump" -d -M no-aliases "$dir/guest.elf" > "$dir/guest.asm"
    timeout 60 "$gem5" --listener-mode=off --outdir="$dir" \
        --debug-flags=O3RegPressure,O3RegProgress,Rename,FreeList \
        --debug-start=8000000 --debug-file=events.gz \
        "$config" "$dir/guest.elf" > "$dir/run.log" 2>&1
    python3 -B "$here/check.py" "$dir"
}

pids=()
for op in jal jalr jr vsetvl vsetvli vsetivli vector csr lr sc amo gate; do
    run_case "$op" &
    pids+=("$!")
done
status=0
for pid in "${pids[@]}"; do
    wait "$pid" || status=1
done
run_case vset_free
exit "$status"
