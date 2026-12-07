#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail

src=$(cd -- "$(dirname -- "$0")" && pwd)
if [[ $# != 1 || ! $1 =~ ^[[:alnum:]][[:alnum:]_.-]*$ ]]; then
    echo "Usage: $0 NEW_BATCH_NAME" >&2
    exit 2
fi
repo=$(git -C "$src" rev-parse --show-toplevel)
suite=$(dirname "$(dirname "$src")")
export DASICS_REAL_BATCH DASICS_DELAY_BATCH PYTHONDONTWRITEBYTECODE=1
DASICS_REAL_BATCH=$(realpath -e -- "${DASICS_REAL_BATCH:?Set to the real_spec_borrowing batch}")
DASICS_DELAY_BATCH=$(realpath -e -- "${DASICS_DELAY_BATCH:?Set to the borrow_delay_sweep batch}")
test -r "$DASICS_REAL_BATCH/bzip-main-sort/build/hw.elf"
test -r "$DASICS_DELAY_BATCH/delay-sweep.csv"
variant=build/RISCV_DASICS
runs="$suite/build/runs"
mkdir -p -- "$runs"
batch="$runs/$1"
mkdir -- "$batch"
cp "$src"/{config.py,run-mainsort.py,verify-adaptive.py,prefix_probe.py} "$batch/"
cd "$batch"
exec > >(tee verify.log) 2>&1
finish() {
    local rc=$?
    printf 'Finished %s exit=%d\n' "$(date -Is)" "$rc"
    printf '%d\n' "$rc" > final.exit
}
trap finish EXIT
printf 'Started %s on %s\n' "$(date -Is)" "$(hostname)"
mkdir adaptive-source
git -C "$repo" rev-parse HEAD > base-commit.txt
git -C "$repo" archive HEAD | tar xf - -C adaptive-source
for patchfile in "$suite/borrow_delay_sweep/borrow-delay.patch" "$src/adaptive.patch"; do
    patch -d adaptive-source --batch --fuzz=0 -p1 < "$patchfile"
done
cache="$DASICS_DELAY_BATCH/delay-source/$variant"
if [[ -d "$cache/gem5.build" ]]; then
    mkdir -p "adaptive-source/$variant"
    rsync -a --exclude=/gem5.opt "$cache/" "adaptive-source/$variant/"
fi
make -C adaptive-source riscv-dasics LOG_DIR="$batch/build-logs"
(
    cd adaptive-source
    read -ra python_includes <<< "$(/usr/bin/python3-config --includes)"
    g++ -std=c++20 -O2 -fPIC -shared -DTRACING_ON=1 -Isrc -I"$variant" \
        -Iext -Iext/pybind11/include -Iext/softfloat -Iext/fputils/include \
        "${python_includes[@]}" "$src/prefix_probe.cc" \
        -o "$batch/libprefix_observer.so"
)

pids=()
for input in program dryer; do
    for mode in 0 1 adaptive; do
        python3 run-mainsort.py "$input" "$mode" > "$input-$mode.log" 2>&1 &
        pids+=($!)
    done
done
rc=0
for pid in "${pids[@]}"; do wait "$pid" || rc=1; done
if ((rc)); then
    echo "A mainSort case failed. Inspect the per-input, per-policy logs." >&2
    exit "$rc"
fi
python3 verify-adaptive.py
