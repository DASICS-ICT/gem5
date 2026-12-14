#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
out=${1:-plain/check}
mkdir "$out"
ln -s "$PWD/reference4/avisc-input.bin" "$out/avisc-input.bin"
(
    cd "$out"
    qemu-riscv64 "$OLDPWD/guest/plain.elf" > stdout 2> stderr
)
cmp reference4/avisc-output.bin "$out/avisc-output.bin"
echo "ABI replay agrees with the original QEMU call."
