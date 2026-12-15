#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
src=$(cd "$here/../../src" && pwd)
common=$(cd "$src/../../riscv-dasics-reg-protection/src" && pwd)
repo=$(cd "$here/../../../../../.." && pwd)
gem=${2:-"$repo/build/RISCV_DASICS/gem5.opt"}
mkdir -- "${1:?Usage: run.sh OUTPUT [GEM5]}"
out=$(cd "$1" && pwd)

run_one() {
    local mode=$1 dir="$out/$1"
    local -a config=("$src/config.py" --float-regs 33)
    if [[ $mode == late ]]; then
        config=("$here/../edges/config.py" --case owner-only)
    fi
    mkdir "$dir"
    riscv64-linux-gnu-gcc -march=rv64imafdc_zicsr -mabi=lp64d -nostdlib \
        -nostartfiles -static -no-pie -Wl,--build-id=none -I"$common" \
        -Wl,-T,"$common/link.ld" "-D${mode^^}" "$here/redirect.S" \
        -o "$dir/guest.elf"
    riscv64-linux-gnu-nm --defined-only "$dir/guest.elf" > "$dir/symbols"
    timeout 60s "$gem" --listener-mode=off --outdir="$dir" \
        --debug-flags=O3RegPressure,IQ,IEW,LSQUnit,Commit,FreeList,ROB \
        --debug-start=8000000 --debug-file=events.gz \
        "${config[@]}" "$dir/guest.elf" > "$dir/guest.log" 2>&1
    python3 -B "$here/check.py" "$dir"
}
jobs=()
for mode in order page denied branch late; do
    run_one "$mode" &
    jobs+=("$!")
done
rc=0
for pid in "${jobs[@]}"; do
    wait "$pid" || rc=1
done
exit "$rc"
