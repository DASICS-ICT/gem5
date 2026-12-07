#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
d=$(cd "$(dirname "$0")" && pwd)
repo=$(git -C "$d" rev-parse --show-toplevel)
bz="${V5_SPEC_ROOT:-$repo/tests/test-progs/spec}/riscv-bzip2"
t="$repo/tests/test-progs/dasics"
cd "$d"
mkdir -p build
cc=riscv64-linux-gnu-gcc
cflags=(-O2 -static -march=rv64gc -mabi=lp64d)
"$cc" "${cflags[@]}" capture.c "$bz"/build/objects/src/*.o -lm -Wl,--wrap=BZ2_hbMakeCodeLengths -o build/bzip2-capture.elf
cp "$bz/build/objects/src/huffman.o" build/huff-guard.o
python3 -B isolate.py build/huff-guard.o
riscv64-linux-gnu-objcopy --strip-debug --remove-section=.eh_frame \
    --redefine-sym=BZ2_hbMakeCodeLengths=b_huff \
    --redefine-sym=BZ2_bz__AssertH__fail=b_huff_fail \
    --redefine-sym=__stack_chk_fail=b_huff_stack_fail \
    --redefine-sym=__stack_chk_guard=b_huff_guard_slot \
    --rename-section=.text=.dasics.huff.body build/huff-guard.o build/huff.o
for mode in hw sw; do
  sw=0; [[ $mode != sw ]] || sw=1
  "$cc" "${cflags[@]}" -I"$t/riscv-dasics-printf" -I"$t/riscv-dasics-reg-protection/src" -DSOFTWARE_REGS=$sw \
      replay.c gate.S build/huff.o -Wl,-T,layout.ld -o "build/$mode.elf"
done
