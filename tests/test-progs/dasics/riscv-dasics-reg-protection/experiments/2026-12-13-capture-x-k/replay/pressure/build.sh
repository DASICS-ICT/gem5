#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Compile a passive observer against this batch's experiment model.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
cd "$here/../model"
if [[ -e "$here/profile.so" ]]; then
    echo "Refusing to overwrite $here/profile.so" >&2
    exit 1
fi
read -ra inc <<< "$(/usr/bin/python3-config --includes)"
tmp="$here/profile-$$.so"
env -u LD_LIBRARY_PATH -u LIBRARY_PATH -u CPATH PATH=/usr/bin:/bin \
    /usr/bin/g++ -std=c++20 -O2 -fno-access-control -shared -fPIC -DTRACING_ON=1 \
    -DCAPTURE_MODEL=1 -Ibuild/RISCV_DASICS -Isrc -iquote src/cpu/o3 \
    -Iinclude -Iext -Iext/pybind11/include -Iext/softfloat \
    -Iext/fputils/include "${inc[@]}" "$here/profile.cc" -o "$tmp"
mv -n -- "$tmp" "$here/profile.so"
[[ ! -e "$tmp" && -s "$here/profile.so" ]]
printf 'Observer built against %s\n' "$PWD"
