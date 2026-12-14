#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
z="${V5_SPEC_ROOT:?}/riscv-zeusmp"
flags=(-O2 -static -march=rv64gc -mabi=lp64d)
riscv64-linux-gnu-gcc "${flags[@]}" -c probe.c -o guest/probe.o
riscv64-linux-gnu-gfortran "${flags[@]}" -Wl,--wrap=avisc_ \
    "$z"/build/objects/src/*.o guest/probe.o -o guest/probe.elf
mkdir pilot_probe
cd pilot_probe
cp "$z/data/test/input/zmp_inp" .
qemu-riscv64 ../guest/probe.elf > stdout 2> stderr
cat stderr
