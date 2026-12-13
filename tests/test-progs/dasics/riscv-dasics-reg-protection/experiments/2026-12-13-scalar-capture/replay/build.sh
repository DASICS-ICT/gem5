#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
if [[ $here != */build/runs/* ]]; then
    echo "Copy replay/ to a fresh build/runs/<batch> first." >&2
    exit 1
fi
cd "$(git -C "$here" rev-parse --show-toplevel)"
mkdir "$here/observers"
mkdir "$here/observers/"{all,s0,retire}
read -ra inc <<< "$(/usr/bin/python3-config --includes)"
common=(-O2 -shared -fPIC -std=c++20 -DTRACING_ON=1 -Ibuild/RISCV_DASICS -Isrc -iquote src/cpu/o3 -Iext -Iext/pybind11/include -Iext/softfloat -Iext/fputils/include "${inc[@]}" "$here/profile.cc")
for mode in s0 retire; do
    headers="$here/observers/$mode/include"
    mkdir -p "$headers/cpu/o3"
    version=4ee632e1d8
    if [[ $mode == retire ]]; then version=95af0ffce5; fi
    for file in cpu.hh dyn_inst.hh iew.hh inst_queue.hh lsq.hh lsq_unit.hh rename.hh; do
        git show "$version:src/cpu/o3/$file" > "$headers/cpu/o3/$file"
    done
done
pids=()
for mode in all s0 retire; do
    flag=1
    if [[ $mode == retire ]]; then flag=0; fi
    g++ "-DCAPTURE_MODEL=$flag" -I"$here/observers/$mode/include" "${common[@]}" -o "$here/observers/$mode/profile.so" &
    pids+=($!)
done
rc=0
for pid in "${pids[@]}"; do wait "$pid" || rc=1; done
exit "$rc"
