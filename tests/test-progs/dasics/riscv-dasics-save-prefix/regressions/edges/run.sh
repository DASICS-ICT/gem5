#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
ulimit -c 0

if (($# != 1)); then
    echo "Usage: bash run.sh NEW_OUTDIR" >&2
    exit 2
fi
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../../../../../.." && pwd)
src=$(cd "$here/../../src" && pwd)
common=$(cd "$src/../../riscv-dasics-reg-protection/src" && pwd)
build="$repo/build/RISCV_DASICS"
gem5="$build/gem5.opt"
cross=${CROSS_COMPILE:-riscv64-linux-gnu-}
if [[ ! -x $gem5 ]]; then
    echo "Build $gem5 before running the native probes" >&2
    exit 2
fi
mkdir -- "$1"
out=$(cd -- "$1" && pwd)
export PYTHONDONTWRITEBYTECODE=1
export PYTHONOPTIMIZE=0
python_config=${PYTHON_CONFIG:-python3-config}
includes=$("$python_config" --includes)
read -r -a python_includes <<< "$includes"

# The probe uses private O3 fields. Compile for the same opt layout as gem5.
"${CXX:-g++}" -O1 -shared -fPIC -fno-access-control -std=c++20 \
    -DTRACING_ON=1 -I"$build" -I"$repo/src" -I"$repo/include" -I"$repo/ext" \
    -I"$repo/ext/pybind11/include" -I"$repo/ext/softfloat" \
    -I"$repo/ext/fputils/include" "${python_includes[@]}" \
    "$here/probe.cc" -o "$out/probe.so"
"${cross}gcc" -march=rv64imafdc_zicsr -mabi=lp64d -nostdlib -nostartfiles \
    -static -no-pie -Wl,--build-id=none -I"$common" -Wl,-T,"$common/link.ld" \
    "$here/owner-fault.S" -o "$out/owner-fault.elf"

run_guest() {
    local label=$1 flags=$2 trace=$3 config=$4
    shift 4
    timeout 60s "$gem5" --listener-mode=off --outdir="$out/$label" \
        --debug-flags="$flags" --debug-file="$trace" "$config" \
        --max-pending-borrows 0 0 "$@" > "$out/$label.log" 2>&1 || {
        tail -n 25 "$out/$label.log" >&2
        return 1
    }
}

# Use the very same mixed workload and timings to find and replay a boundary.
run_concurrent() {
    local label=$1 policy=$2
    make -C "$src" --no-print-directory all SAVE_CASE=concurrent \
        CROSS_COMPILE="$cross" CPPFLAGS="-DWRITES=64 -DPOLICY=$policy" \
        OUT="$out/$label.elf"
    run_guest "$label" O3RegPressure save-prefix.trace.gz "$src/config.py" \
        --float-regs 48 "$out/$label.elf"
    grep -F '[OK] DASICS register protection: normal' "$out/$label.log"
    grep -F 'because semi:ADP_Stopped_ApplicationExit.' "$out/$label.log"
}

run_concurrent auto 14 & auto_pid=$!
run_concurrent mix 0 & mix_pid=$!
run_guest owner-only O3RegPressure,FreeList,Rename trace.gz "$here/config.py" \
    --case owner-only "$out/owner-fault.elf" & fault_pid=$!
run_guest partial-auto O3RegPressure trace.gz "$here/config.py" \
    --case partial-auto --library "$out/probe.so" "$out/owner-fault.elf" &
partial_pid=$!
rc=0
for pid in "$mix_pid" "$auto_pid" "$fault_pid" "$partial_pid"; do
    wait "$pid" || rc=1
done
((rc == 0)) || exit 1

pids=()
for label in mixed-boundary reverse-capture; do
    run_guest "$label" O3RegPressure trace.gz "$here/config.py" \
        --case "$label" --library "$out/probe.so" \
        --trace "$out/mix/save-prefix.trace.gz" "$out/mix.elf" &
    pids+=("$!")
done
for pid in "${pids[@]}"; do
    wait "$pid" || rc=1
done
((rc == 0)) || exit 1
grep -F 'PASS partial AUTO squash and training' "$out/partial-auto.log"
grep -F 'PASS injected pre-retirement boundary' "$out/mixed-boundary.log"
grep -F 'PASS reverse same-tick captures' "$out/reverse-capture.log"
python3 -B "$here/check.py" --require-capture --nm "${cross}nm" "$out/auto" "$out"
