#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Prepare an isolated measurement tree without modifying the checked-out O3.
set -euo pipefail
archive=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(git -C "$archive" rev-parse --show-toplevel)
suite=tests/test-progs/dasics/riscv-dasics-reg-protection
batch=${1:?usage: bash prepare.sh NEW_BATCH_NAME}
[[ $batch =~ ^[A-Za-z0-9_-]+$ ]] || exit 2
root="$repo/$suite/build/runs/$batch"
mkdir -p "$repo/$suite/build/runs"
mkdir -- "$root"
cp -R "$archive/replay/." "$root/"
mkdir -- "$root/model" "$root/logs" "$root/results"
git -C "$repo" archive "$(cat "$root/base-commit")" | tar -xf - -C "$root/model"
patch -d "$root/model" --batch --fuzz=0 -p1 -i "$root/measurement.patch"
cd "$root"
cp primary/{run.py,validate.py,protocol.json} pressure/
cp "model/$suite/adaptive_borrowing/loan_budget/sanity/budget.S" checks/guests/
printf 'Prepared %s\n' "$root"
