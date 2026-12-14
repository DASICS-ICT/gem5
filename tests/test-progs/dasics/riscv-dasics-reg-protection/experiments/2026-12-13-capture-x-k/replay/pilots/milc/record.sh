#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
source flags.sh
out=${1:?Usage: bash record.sh NEW_OUTPUT_DIR}
mkdir "$out"
"$cc" "${flags[@]}" -S "$milc/src/reunitarize2.c" -o "$out/original.s"
python3 -B extract.py "$out"
objects=()
for obj in "$milc"/build/objects/src/*.o; do
    if [[ ${obj##*/} != reunitarize2.o ]]; then
        objects+=("$obj")
    fi
done
"$cc" "${flags[@]}" record.c "$out/record.s" -Wl,--wrap=mult_su3_mat_hwvec \
    "${objects[@]}" -o "$out/capture.elf" -lm
cd "$out"
ulimit -c 0
qemu-riscv64 ./capture.elf < "$milc/data/test/input/su3imp.in" \
    > su3imp.out 2> su3imp.err
test "$(stat -c %s su3.calls)" = 40960
test "$(stat -c %s su3.results)" = 43008
if [[ -z "${MILC_PREFIX_ONLY:-}" ]]; then
    cmp su3imp.out "$milc/build/run-qemu/test/01/su3imp.out"
    cmp su3imp.err "$milc/build/run-qemu/test/01/su3imp.err"
fi
cat visits.txt
