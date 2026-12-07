#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
mode=$1
elf=hw
[[ $mode == sw ]] && elf=sw
test "$(stat -c %s ref/work/chroma-outputs.bin)" == 16384
cmp ref/work/chroma-outputs.bin plain/work/chroma-outputs.bin
python3 prep-work.py "$mode"
exec python3 ../common/run.py --policy "$mode" --case "$PWD/$mode" --work "$PWD/$mode/work" \
    --elf "$PWD/guest/$elf.elf" --start chroma_gate_call --end chroma_gate_return \
    --body b_chroma --mark jump=gate_call --mark return_gate=gate_return --mark ret=gate_ret --calls 256 \
    --check-file "chroma-outputs.bin=$PWD/ref/work/chroma-outputs.bin" -- -d foreman_test_encoder_baseline.cfg
