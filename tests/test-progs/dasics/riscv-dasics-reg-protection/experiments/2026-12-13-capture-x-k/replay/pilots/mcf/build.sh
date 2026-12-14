#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
reg="$repo/tests/test-progs/dasics/riscv-dasics-reg-protection"
spec="${SPEC_DIR:-$repo/../gem5-dasics/tests/test-progs/spec}/riscv-mcf"
out="${1:?Pass a fresh output directory}"
mkdir "$out"
out=$(cd "$out" && pwd)
cd "$out"
mkdir capture replay
cc=riscv64-linux-gnu-gcc
obj=riscv64-linux-gnu-objcopy
flags=(-O2 -g -DWANT_STDC_PROTO -DSPEC_CPU -DSPEC_CPU_LP64 -D_FILE_OFFSET_BITS=64
       -march=rv64gc -mabi=lp64d -static -fno-pie -no-pie -Wall -Wextra
       -I"$spec/src" -I"$reg/src" -I"$reg/../riscv-dasics-printf"
       -Wl,--wrap=read_min,--wrap=primal_bea_mpp,--build-id=none)
objects=("$spec"/build/objects/src/*.o)
"$cc" "${flags[@]}" -DCAPTURE "${objects[@]}" "$here/prefix.c" -lm -o capture.elf
for i in "${!objects[@]}"; do
    if [[ ${objects[i]} == */pbeampp.o ]]; then
        "$obj" --strip-debug \
            --rename-section .text=.mcf.text \
            --rename-section .data=.mcf.data \
            --rename-section .bss=.mcf.bss "${objects[i]}" body.o
        objects[i]=body.o
    fi
done
for mode in plain hw; do
    extra=()
    if [[ $mode == plain ]]; then extra=(-DPLAIN_REPLAY); fi
    "$cc" "${flags[@]}" "${extra[@]}" "${objects[@]}" \
        "$here/prefix.c" "$here/gate.S" -DSOFTWARE_REGS=0 \
        -Wl,-T,"$here/layout.ld" -lm -o "$mode.elf"
done
for mode in plain hw; do
    riscv64-linux-gnu-objdump -d -j .mcf_body "$mode.elf" > "$mode.asm"
    "$obj" -O binary --only-section=.mcf_body "$mode.elf" "$mode.body"
done
cmp hw.body plain.body
(
    cd capture
    qemu-riscv64 ../capture.elf "$spec/data/test/input/inp.in"
)
(
    cd replay
    qemu-riscv64 ../plain.elf ../capture/graph.bin
)
cmp capture/selected.bin replay/selected.bin
/usr/bin/python3 -B "$here/verify.py" "$out" "$spec"
