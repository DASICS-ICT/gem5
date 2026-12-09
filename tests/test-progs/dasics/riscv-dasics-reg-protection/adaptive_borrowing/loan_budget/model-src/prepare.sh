#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
batch=$(dirname "$here")
repo=${GEM5_REPO_DIR:-$(git -C "$here" rev-parse --show-toplevel)}
base=b038384d360e1091cd47eb45e513ba3235f55e5f
variant=build/RISCV_DASICS
mkdir -- "$batch/model"
git -C "$repo" archive "$base" | tar -xf - -C "$batch/model"
printf '%s\n' "$base" > "$batch/model-base.txt"
if [[ -x "$repo/$variant/gem5.opt" ]]; then
    mkdir -p "$batch/model/$variant"
    rsync -a --exclude=/gem5.opt "$repo/$variant/" "$batch/model/$variant/"
fi
touch "$batch/model-copy.ready"
