#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
batch=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$batch" rev-parse --show-toplevel)
cd "$repo"
# Match the tracing-enabled O3 build and the Python headers used by gem5.
read -ra py_includes <<< "$(/usr/bin/python3-config --includes)"
exec /usr/bin/g++ -O2 -fPIC -std=c++20 -shared -DTRACING_ON=1 -Isrc \
    -Ibuild/RISCV_DASICS -Iext -Iext/softfloat -Iext/fputils/include \
    "${py_includes[@]}" -Iext/pybind11/include \
    -o "$batch/libprefix_observer.so" "$batch/prefix_probe.cc"
