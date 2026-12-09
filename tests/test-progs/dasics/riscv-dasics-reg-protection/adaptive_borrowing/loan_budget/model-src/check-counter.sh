#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
src=$(cd -- "$(dirname -- "$0")" && pwd)
out="$(dirname "$src")/sanity"
mkdir -p "$out"
c++ -std=c++20 -Wall -Wextra -Werror -O2 "$src/check-counter.cc" -o "$out/check-counter"
"$out/check-counter"
