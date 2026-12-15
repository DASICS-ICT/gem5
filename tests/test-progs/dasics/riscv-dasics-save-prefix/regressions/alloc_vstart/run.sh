#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
ulimit -c 0
here=$(cd "$(dirname "$0")" && pwd)
suite=$(cd "$here/../.." && pwd)
root=$(cd "$suite/../../../.." && pwd)
common="$suite/../riscv-dasics-reg-protection/src"
sim=${2:-"$root/build/RISCV_DASICS/gem5.opt"}
cross=${CROSS_COMPILE:-riscv64-linux-gnu-}
mkdir "${1:?Usage: [LOAN_BASELINE=1] bash run.sh NEW_OUTPUT [GEM5]}"
out=$(cd "$1" && pwd)

run_case() {
    local op=$1 mode=$2 dir="$out/$1-$2"
    local flags=O3RegPressure,IEW,Commit,ROB,RiscvMisc
    local config profile
    mkdir "$dir"
    "${cross}gcc" -march=rv64gcv_zicsr -mabi=lp64d -nostdlib -nostartfiles \
        -static -no-pie -Wl,--build-id=none -I"$common" -DVECTOR_ABI=1 \
        "-D${op^^}" "-DSQUASH=$mode" "-Wl,-T,$common/link.ld" \
        "$here/guest.S" -o "$dir/guest.elf"
    "${cross}nm" --defined-only "$dir/guest.elf" > "$dir/symbols"
    "${cross}objdump" -d -M no-aliases "$dir/guest.elf" > "$dir/guest.asm"
    for profile in full pressure; do
        config="$root/configs/dasics/riscv_dasics_o3_v5_full.py"
        if [[ $profile == pressure ]]; then config="$suite/src/config.py"; fi
        timeout 60 "$sim" --listener-mode=off --outdir="$dir/$profile" \
            --debug-flags="$flags" --debug-start=8000000 --debug-file=events.gz \
            "$config" "$dir/guest.elf" > "$dir/$profile.log" 2>&1
        python3 -B "$here/check.py" "$dir/$profile"
    done
}

jobs=()
for op in control vsetvl vsetvli vsetivli; do
    for mode in 0 1; do
        run_case "$op" "$mode" &
        jobs+=("$!")
    done
done
status=0
for pid in "${jobs[@]}"; do
    wait "$pid" || status=1
done
exit "$status"
