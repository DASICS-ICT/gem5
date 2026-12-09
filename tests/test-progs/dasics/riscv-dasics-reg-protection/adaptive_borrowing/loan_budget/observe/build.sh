#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
repo=${GEM5_REPO_DIR:-$(git -C "$here" rev-parse --show-toplevel)}
src=$(realpath -e "$1")
joint="$repo/tests/test-progs/dasics/riscv-dasics-reg-protection/adaptive_borrowing/real_functions/joint"
cd "$src"
read -ra pyinc <<< "$(/usr/bin/python3-config --includes)"
g++ -O2 -fPIC -shared -std=c++20 -DTRACING_ON=1 -Ibuild/RISCV_DASICS -Isrc -Iinclude \
   -Iext -Iext/pybind11/include -Iext/softfloat -Iext/fputils/include "${pyinc[@]}" \
   "$joint/heldout-observer.cc" "$here/provenance.cc" -o "$here/observer.so"
