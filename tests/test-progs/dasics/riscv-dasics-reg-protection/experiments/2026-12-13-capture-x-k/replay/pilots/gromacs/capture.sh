#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
case_dir=${GROMACS:?Set GROMACS to the absolute riscv-gromacs directory}
flags=(-O2 -march=rv64gc -mabi=lp64d)
mkdir -p reference
riscv64-linux-gnu-gcc "${flags[@]}" -Wall -Wextra -Werror -c capture.c -o reference/capture.o
riscv64-linux-gnu-gfortran "${flags[@]}" -static -o reference/capture.elf \
    "$case_dir"/build/objects/src/*.o reference/capture.o -Wl,--wrap=inl1130_
cd reference
ln -s "$case_dir/data/test/input/gromacs.tpr" gromacs.tpr
qemu-riscv64 capture.elf -silent -deffnm gromacs -nice 0
