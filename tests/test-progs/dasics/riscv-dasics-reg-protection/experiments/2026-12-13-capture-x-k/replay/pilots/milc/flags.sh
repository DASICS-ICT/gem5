# SPDX-License-Identifier: BSD-3-Clause
root=$(git rev-parse --show-toplevel)
milc="${V5_SPEC_ROOT:-$root/../gem5-dasics/tests/test-progs/spec}/riscv-milc"
flags=(-O2 -static -march=rv64gc -mabi=lp64d -DSPEC_CPU -DNDEBUG
    -D_FILE_OFFSET_BITS=64 -DSPEC_CPU_LP64 -DFN -DFAST
    -DCONGRAD_TMP_VECTORS -DDSLASH_TMP_LINKS -I"$milc/src")
cc=riscv64-linux-gnu-gcc
