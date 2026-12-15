#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
ulimit -c 0
if (( $# < 1 || $# > 2 )); then
    echo 'Usage: bash run.sh NEW_OUTDIR [GEM5]' >&2
    exit 2
fi
here=$(cd "$(dirname "$0")" && pwd)
src=$(cd "$here/../../src" && pwd)
common=$(cd "$src/../../riscv-dasics-reg-protection/src" && pwd)
repo=$(cd "$here/../../../../../.." && pwd)
gem5=${2:-"$repo/build/RISCV_DASICS/gem5.opt"}
cross=${CROSS_COMPILE:-riscv64-linux-gnu-}
mkdir -- "$1"
out=$(cd "$1" && pwd)
export PYTHONDONTWRITEBYTECODE=1

run_one() {
    local bank=$1 mode=$2 fp=0
    local dir="$out/$1-$2"
    local flags=O3RegPressure,Rename,IQ,MemDepUnit,IEW,LSQUnit,Commit,ROB
    local -a args=()
    mkdir "$dir"
    if [[ $bank == fpr ]]; then
        fp=1
        args=(--float-regs 48)
    fi
    if [[ $mode == storeset ]]; then
        flags+=,StoreSet
    fi
    "${cross}gcc" -march=rv64imafdc_zicsr -mabi=lp64d -nostdlib \
        -nostartfiles -static -no-pie -Wl,--build-id=none -I"$common" \
        -Wl,-T,"$common/link.ld" -DFLOAT_DEST=$fp "-D${mode^^}" \
        "$here/guest.S" -o "$dir/guest.elf"
    "${cross}nm" --defined-only "$dir/guest.elf" > "$dir/symbols"
    # Skip the machine-mode BSS zeroing loop in the fixed pressure model.
    # The checker still requires PROREG and every event after protection.
    timeout 60s "$gem5" --listener-mode=off --outdir="$dir" \
        --debug-flags="$flags" --debug-start=8000000 --debug-file=trace.gz \
        "$src/config.py" "${args[@]}" "$dir/guest.elf" \
        > "$dir/guest.log" 2>&1
    python3 -B "$here/check.py" "$dir"
}

jobs=()
for bank in gpr fpr; do
    for mode in ready delay partial cold barrier storeset; do
        run_one "$bank" "$mode" &
        jobs+=("$!")
    done
done
rc=0
for pid in "${jobs[@]}"; do
    wait "$pid" || rc=1
done
exit "$rc"
