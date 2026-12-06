#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
src=$(cd -- "$(dirname -- "$0")" && pwd)
usage="Usage: bash $0 [--native-screen] NEW_BATCH_NAME"
screen=false
if [[ ${1:-} == --native-screen ]]; then screen=true; shift; fi
if [[ $# != 1 || ! $1 =~ ^[[:alnum:]][[:alnum:]_.-]*$ ]]; then
    echo "$usage" >&2
    exit 2
fi
repo=$(git -C "$src" rev-parse --show-toplevel)
export V5_SPEC_ROOT
V5_SPEC_ROOT=$(realpath -e -- "${V5_SPEC_ROOT:-$repo/tests/test-progs/spec}")
test -x "$repo/build/RISCV_DASICS/gem5.opt"
for name in bzip2 h264ref; do
    test -r "$V5_SPEC_ROOT/riscv-$name/build/$name.elf" || {
        echo "Missing ordinary RV64 build for $name in $V5_SPEC_ROOT" >&2
        exit 1
    }
done
runs=$(dirname "$src")/build/runs
batch="$runs/$1"
mkdir -p -- "$runs"
mkdir -- "$batch"
cp -R -- "$src"/. "$batch/"
cd "$batch"
export PYTHONDONTWRITEBYTECODE=1
exec > >(tee verify.log) 2>&1
finish() {
    local rc=$?
    printf 'Finished %s exit=%d\n' "$(date -Iseconds)" "$rc"
    printf '%d\n' "$rc" > final.exit
}
trap finish EXIT
printf 'Started %s on %s\n' "$(date -Iseconds)" "$(hostname)"
git -C "$repo" log -1 --format='%H %s' > source-version.txt
common="$(dirname "$src")/v5_full_comparison"
cp "$common/prefix_probe.py" .
read -ra python_includes <<< "$(/usr/bin/python3-config --includes)"
/usr/bin/g++ -std=c++20 -O2 -shared -fPIC -DTRACING_ON=1 \
    -I"$repo/src" -I"$repo/build/RISCV_DASICS" -I"$repo/ext" \
    -I"$repo/ext/softfloat" -I"$repo/ext/fputils/include" \
    -I"$repo/ext/pybind11/include" "${python_includes[@]}" \
    "$common/prefix_probe.cc" borrower_observer.cc -o libprefix_observer.so
pids=()
bash bzip-main-sort/run.sh > bzip.log 2>&1 & pids+=($!)
for model in h264-dct h264-dist; do
    bash h264-run.sh "$model" > "$model.log" 2>&1 & pids+=($!)
done
if "$screen"; then
    bash native-screen.sh > native-screen.log 2>&1 & pids+=($!)
fi
rc=0
for pid in "${pids[@]}"; do wait "$pid" || rc=1; done
if ((rc)); then
    echo "A measurement failed. See $batch/*.log" >&2
    exit "$rc"
fi
python3 -B summarize-real.py
python3 -B counter-deltas.py
