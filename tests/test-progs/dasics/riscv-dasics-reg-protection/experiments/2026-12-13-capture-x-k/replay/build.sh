#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
test -f model/src/cpu/o3/xk_measure.hh
make -C model riscv-dasics JOBS="${JOBS:-$(nproc)}" LOG_DIR="$PWD/logs/scons"
bash primary/build.sh
bash pressure/build.sh
src="$PWD/model/tests/test-progs/dasics/riscv-dasics-reg-protection/src"
for test in rollback budget; do
    out=checks/guests/$test.elf
    [[ ! -e $out ]] || exit 1
    riscv64-linux-gnu-gcc -march=rv64imafdc_zicsr -mabi=lp64d -nostdlib \
        -nostartfiles -static -no-pie -Wl,--build-id=none -I"$src" \
        -Wl,-T,"$src/link.ld" -o "$out" "checks/guests/$test.S"
done
