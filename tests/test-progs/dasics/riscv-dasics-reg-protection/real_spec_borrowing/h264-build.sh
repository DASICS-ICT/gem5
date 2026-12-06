#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$1"
repo=$(git rev-parse --show-toplevel)
common="$repo/tests/test-progs/dasics"
ordinary="${V5_SPEC_ROOT:-$repo/tests/test-progs/spec}/riscv-h264ref"
flags=(-O2 -fsigned-char -DSPEC_CPU -DNDEBUG -D_FILE_OFFSET_BITS=64
       -DSPEC_CPU_LP64 -static -march=rv64gc -mabi=lp64d)
case "${PWD##*/}" in
    h264-dct)
        count=256
        units=(body sign)
        link=(-Wl,--wrap=dct_luma_16x16)
        gate=()
        ;;
    h264-dist)
        count=1
        units=(body image-wrapped)
        link=()
        gate=(-DDISTORTION)
        ;;
    *) echo "Expected h264-dct or h264-dist." >&2; exit 2 ;;
esac
mkdir -p guest
python3 -B ../h264-prepare.py "$ordinary" "${flags[@]}"
objects=()
for obj in "$ordinary"/build/objects/src/*.o; do
    if [[ $count == 1 && ${obj##*/} == image.o ]]; then continue; fi
    objects+=("$obj")
done
unit_objects=()
for unit in "${units[@]}"; do
    if [[ $unit == image-wrapped ]]; then
        objects+=("guest/$unit.o")
    else
        unit_objects+=("guest/$unit.o")
    fi
    riscv64-linux-gnu-gcc "${flags[@]}" -c "guest/$unit.S" -o "guest/$unit.o"
done
for policy in sw hw ref plain; do
    defs=()
    case "$policy" in
        ref) defs=(-DGOLD) ;;
        plain) defs=(-DPLAIN) ;;
    esac
    riscv64-linux-gnu-gcc "${flags[@]}" "-DH264_CALLS=$count" -I"$ordinary/src" \
        "${defs[@]}" -c view.c -o "guest/view-$policy.o"
    p=0
    if [[ $policy == sw ]]; then p=1; fi
    riscv64-linux-gnu-gcc "${flags[@]}" "-DSOFTWARE_REGS=$p" "${gate[@]}" \
        -I"$common/riscv-dasics-printf" -I"$common/riscv-dasics-reg-protection/src" \
        -c ../h264-gate.S -o "guest/gate-$policy.o"
    riscv64-linux-gnu-gcc "${flags[@]}" "${link[@]}" -Wl,-T,layout.ld \
        -o "guest/$policy.elf" "${objects[@]}" "guest/view-$policy.o" \
        "guest/gate-$policy.o" "${unit_objects[@]}" -lm
done
