#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
source flags.sh
out=${1:?Usage: bash build.sh NEW_GUEST_DIR}
mkdir "$out"
inc="$root/tests/test-progs/dasics"
for mode in hw plain; do
    defs=()
    if [[ "$mode" == plain ]]; then defs=(-DPLAIN); fi
    "$cc" "${flags[@]}" -I"$inc/riscv-dasics-printf" \
        -I"$inc/riscv-dasics-reg-protection/src" -DSOFTWARE_REGS=0 \
        "${defs[@]}" -Wl,-T,layout.ld replay.c gate.S inputs/body.s \
        -o "$out/$mode.elf" -lm
done
mkdir "$out/check"
cd "$out/check"
ln -s ../../inputs/su3.calls su3.calls
qemu-riscv64 ../plain.elf
cmp su3.results ../../inputs/su3.results
