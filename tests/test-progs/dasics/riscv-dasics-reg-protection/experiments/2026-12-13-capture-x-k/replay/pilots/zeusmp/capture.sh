#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
z="${V5_SPEC_ROOT:?}/riscv-zeusmp"
flags=(-O2 -static -march=rv64gc -mabi=lp64d)
riscv64-linux-gnu-gcc "${flags[@]}" -c capture.c -o guest/capture4.o
riscv64-linux-gnu-gfortran "${flags[@]}" -Wl,--wrap=avisc_ \
    "$z"/build/objects/src/*.o guest/capture4.o -o guest/capture4.elf
mkdir reference4
cd reference4
test ! -e avisc-input.bin && test ! -e avisc-output.bin || exit 1
cp "$z/data/test/input/zmp_inp" .
qemu-riscv64 ../guest/capture4.elf > stdout 2> stderr
test -s avisc-input.bin && test -s avisc-output.bin
cat stderr
