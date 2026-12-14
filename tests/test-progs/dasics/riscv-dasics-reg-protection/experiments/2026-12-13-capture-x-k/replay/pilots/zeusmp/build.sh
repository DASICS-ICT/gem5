#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
z="${V5_SPEC_ROOT:?}/riscv-zeusmp"
reg=$(realpath ../../../../..)
test -f "$reg/src/context.h"
gcc=riscv64-linux-gnu-gcc
flags=(-O2 -static -march=rv64gc -mabi=lp64d -Wall -Wextra -Werror)
includes=(-I"$reg/src" -I"$reg/../riscv-dasics-printf")
riscv64-linux-gnu-objcopy --rename-section .text=.avisc.body \
    --rename-section .rodata.cst8=.avisc.const \
    "$z/build/objects/src/avisc.o" guest/avisc.o
"$gcc" "${flags[@]}" -c replay.c -o guest/replay.o
link() {
    local name=$1 check=$2
    shift 2
    "$gcc" "${flags[@]}" "${includes[@]}" -DSOFTWARE_REGS=0 -DCHECK_ABI="$check" \
        "$@" -c gate.S -o "guest/$name-gate.o"
    "$gcc" "${flags[@]}" -Wl,-T,layout.ld -Wl,--build-id=none \
        -o "guest/$name.elf" guest/replay.o "guest/$name-gate.o" guest/avisc.o
}
link layout 0 -DROOT_SLOT=0 -DGRID_SLOT=0 -DFIELD_SLOT=0
mapfile -t slots < <(python3 -B slots.py)
test "${#slots[@]}" = 3
link hw 0 "${slots[@]}"
link plain 1 "${slots[@]}"
