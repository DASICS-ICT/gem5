#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Usage: PYTHON_CONFIG=/usr/bin/python3-config bash run.sh NEW_OUTDIR
set -euo pipefail
ulimit -c 0
here=$(cd "$(dirname "$0")" && pwd)
src=$(cd "$here/../../src" && pwd)
repo=$(cd "$src/../../../../.." && pwd)
cross=${CROSS_COMPILE:-riscv64-linux-gnu-}
build="$repo/build/RISCV_DASICS"
gem5=${GEM5:-$build/gem5.opt}
mkdir -- "${1:?Specify a new output directory}"
out=$(cd "$1" && pwd)
export PYTHONDONTWRITEBYTECODE=1
export PYTHONOPTIMIZE=0

read -ra includes <<< "$("${PYTHON_CONFIG:-python3-config}" --includes)"
read -ra extra <<< "${EXTRA_CPPFLAGS:-}"
"${CXX:-g++}" -O1 -shared -fPIC -std=c++20 -DTRACING_ON=1 \
    "${extra[@]}" -I"$build" -I"$repo/src" -I"$repo/include" -I"$repo/ext" \
    -I"$repo/ext/pybind11/include" -I"$repo/ext/softfloat" \
    -I"$repo/ext/fputils/include" "${includes[@]}" \
    "$here/probe.cc" -o "$out/probe.so"
make -C "$src" --no-print-directory all SAVE_CASE=concurrent \
    CROSS_COMPILE="$cross" OUT="$out/mix.elf"

run() {
    local case_name=$1 config=$2 elf=$3
    timeout 120s "$gem5" --listener-mode=off --outdir="$out/$case_name" \
        --debug-flags=O3RegPressure,FreeList,Commit,IQ --debug-file=trace.gz \
        "$config" --float-regs 48 --max-pending-borrows 0 0 "$elf" \
        > "$out/$case_name.log" 2>&1 || {
        tail -n 24 "$out/$case_name.log" >&2
        return 1
    }
    grep -F '[OK] DASICS register protection: normal' "$out/$case_name.log"
    grep -F 'because semi:ADP_Stopped_ApplicationExit.' "$out/$case_name.log"
}
run reference "$src/config.py" "$out/mix.elf"
run redirect "$here/config.py" "$out/mix.elf"
make -C "$src" --no-print-directory all SAVE_CASE=load \
    CROSS_COMPILE="$cross" CPPFLAGS="-DCOLD_FRAME -DPOST_WRITES=0" \
    OUT="$out/ordinary.elf"
run ordinary "$src/config.py" "$out/ordinary.elf"
common="$src/../../riscv-dasics-reg-protection/src"
"${cross}gcc" -march=rv64imafdc_zicsr -mabi=lp64d -nostartfiles -nostdlib \
    -no-pie -static -Wl,--build-id=none -I"$common" -Wl,-T,"$common/link.ld" \
    "$here/triple.S" -o "$out/triple.elf"
run triple "$src/config.py" "$out/triple.elf"
mkdir "$out/pressure"
timeout 120s python3 -B "$src/check_prefix.py" --case concurrent \
    "${cross}nm" "$gem5" "$here/pressure.py" "$out/mix.elf" \
    --outdir "$out/pressure" >"$out/pressure.log" 2>&1 || {
    tail -24 "$out/pressure.log" >&2
    exit 1
}
python3 -B "$here/check.py" "$out" "${cross}nm"
