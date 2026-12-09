#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
src=$(cd -- "$(dirname -- "$0")" && pwd)
cd -- "${DASICS_LOAN_BUDGET_BATCH:?}/model"
build=build/RISCV_DASICS
target="$src/observer.so"
exec 9>"$src/build.lock"
flock 9
test -x "$build/gem5.opt"
if [[ $target -nt $src/observer.cc && $target -nt $build/gem5.opt ]]; then
    exit 0
fi
read -ra includes <<< "$(/usr/bin/python3-config --includes)"
trap 'rm -f "$src/observer-tmp.so"' EXIT
g++ -fPIC -shared -O2 -std=c++20 -DTRACING_ON=1 -Isrc "-I$build" \
    -Iinclude -Iext -Iext/pybind11/include -Iext/softfloat \
    -Iext/fputils/include "${includes[@]}" "$src/observer.cc" \
    -o "$src/observer-tmp.so"
mv -- "$src/observer-tmp.so" "$target"
