#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Usage: bash controls/run.sh [fresh-label]
set -euo pipefail
ulimit -c 0
here=$(cd -- "$(dirname -- "$0")" && pwd)
model=$(cd -- "$here/../model" && pwd)
suite="$model/tests/test-progs/dasics/riscv-dasics-reg-protection"
label=${1:-cases}
[[ $label =~ ^[a-zA-Z0-9_-]+$ ]] || exit 2
export PYTHONDONTWRITEBYTECODE=1 PYTHONOPTIMIZE=0
export LC_ALL=C OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
export PATH=/usr/bin:/bin
unset LD_LIBRARY_PATH PYTHONPATH LIBRARY_PATH CPATH PKG_CONFIG_PATH
cd "$here"
batch="$here/$label"
mkdir -- "$batch"
stamp() { date -Is; }
finish() {
    local rc=$?
    printf '%s Finish controls exit=%d\n' "$(stamp)" "$rc"
    printf '%d\n' "$rc" > "$batch/exit-code"
}
trap finish EXIT
printf '%s Start controls host=%s directory=%s\n' \
    "$(stamp)" "$(hostname)" "$batch"
python3 -B driver.py preflight
test -x "$model/build/RISCV_DASICS/gem5.opt"
mkdir "$batch/probe"
cp -- "$suite/v5_full_comparison/prefix_probe.py" "$batch/probe/"
read -ra includes <<< "$(/usr/bin/python3-config --includes)"
(
    cd "$model"
    /usr/bin/g++ -O2 -shared -fPIC -DTRACING_ON=1 -std=c++20 \
        -Isrc -Ibuild/RISCV_DASICS -Iext -Iext/softfloat \
        -Iext/fputils/include -Iext/pybind11/include "${includes[@]}" \
        -o "$batch/probe/libprefix_observer.so" \
        "$suite/v5_full_comparison/prefix_probe.cc"
)
python3 -B -u driver.py run "$batch"
