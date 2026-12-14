#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
case_dir=${GROMACS:?Set GROMACS to the absolute riscv-gromacs directory}
flags=(-O2 -march=rv64gc -mabi=lp64d)
mkdir survey
cd survey
ln -s "$case_dir/data/test/input/gromacs.tpr" gromacs.tpr
riscv64-linux-gnu-gcc "${flags[@]}" -c ../survey.c -o survey.o
riscv64-linux-gnu-gfortran "${flags[@]}" -static -o survey.elf \
    "$case_dir"/build/objects/src/*.o survey.o \
    -Wl,--wrap=inl3300_,--wrap=inl1120_,--wrap=inl1130_,--wrap=inl0300_
qemu-riscv64 survey.elf -silent -deffnm gromacs -nice 0 >survey.out 2>survey.err
[[ $(grep -c ' inl1130 ' survey.err) == 36 ]]
