#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
batch=$(cd -- "$(dirname -- "$0")" && pwd)
cd "$batch"
repo=$(git rev-parse --show-toplevel)
snapshot="$batch/screen-source"
mkdir -- "$snapshot"
git -C "$repo" archive HEAD | tar -xf - -C "$snapshot"
git -C "$repo" rev-parse HEAD > native-source-version
python3 -B native-screen-patch.py
variant=build/RISCV_DASICS
mkdir -p -- "$snapshot/$variant"
rsync -a --exclude=/gem5.opt "$repo/$variant/" "$snapshot/$variant/"
make -C "$snapshot" riscv-dasics LOG_DIR="$batch/native-build-log"
pids=()
for item in h264ref:01:217592856500 bzip2:01:259103675000 bzip2:02:223220758000; do
    IFS=: read -r name id ticks <<< "$item"
    python3 -B native-screen-run.py "$name" "$id" "$ticks" > "screen-$name-$id.log" 2>&1 &
    pids+=($!)
done
rc=0
for pid in "${pids[@]}"; do wait "$pid" || rc=1; done
if ((rc)); then exit "$rc"; fi
python3 -B native-screen-final.py
