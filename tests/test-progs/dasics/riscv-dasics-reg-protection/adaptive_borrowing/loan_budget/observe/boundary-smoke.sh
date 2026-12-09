#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
batch=$(dirname "$here")
export GEM5_REPO_DIR
GEM5_REPO_DIR=${GEM5_REPO_DIR:-$(git -C "$here" rev-parse --show-toplevel)}
src="$GEM5_REPO_DIR/tests/test-progs/dasics/riscv-dasics-reg-protection/src"
cd "$here"
exec > >(tee -a boundary-smoke.log) 2>&1
finish() { rc=$?; echo "Finished $(date -Is) exit=$rc"; echo "$rc" >boundary-smoke.exit; }
trap finish EXIT
echo "Started $(date -Is) on $(hostname)"
try_mode() (
 mode=$1; d="$here/boundary-$mode"
 mkdir -p "$d"
 riscv64-linux-gnu-gcc -march=rv64imafdc_zicsr -mabi=lp64d -nostdlib -nostartfiles -static -no-pie -Wl,--build-id=none "-DOVERWRITE=$mode" -I"$src" -Wl,-T,"$src/link.ld" -o "$d/guest.elf" boundary-smoke.S
 timeout 90s "$batch/model/build/RISCV_DASICS/gem5.opt" --listener-mode=off --outdir="$d/m5out" "$here/smoke-config.py" "$d/guest.elf" >"$d/gem5.log" 2>&1
 rg -q '\[OK\] DASICS register protection' "$d/gem5.log"
 python3 "$here/check-boundary.py" "$d/m5out/provenance.csv" "$mode"
)
try_mode 0 & a=$!
try_mode 1 & b=$!
rc=0
wait "$a" || rc=1
wait "$b" || rc=1
exit "$rc"
