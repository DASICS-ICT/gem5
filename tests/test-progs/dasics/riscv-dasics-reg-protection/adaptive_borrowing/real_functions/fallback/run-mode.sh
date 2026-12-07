#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
mode=$1
bz="${V5_SPEC_ROOT:?Set V5_SPEC_ROOT to the prepared SPEC cases}/riscv-bzip2"
cd "$(dirname "$0")"
root=$PWD
case_dir="$root/runs/$mode"
work="$case_dir/work"
mkdir -p "$work"
guestelf=hw
if [[ $mode == sw ]]; then guestelf=sw; fi
ln -s "$bz/data/test/input/dryer.jpg" "$work/dryer.jpg"
args=()
for buffer in fmap eclass bhtab; do
    ln -s "$root/capture/after/$buffer.bin" "$work/ref-$buffer.bin"
    args+=(--check-file "$buffer.bin=$root/capture/after/$buffer.bin")
done
python3 ../common/run.py --policy "$mode" --case "$case_dir" --work "$work" \
    --elf "$root/build/$guestelf.elf" --start sort_gate --end gate_ret --body b_fallback_sort \
    --calls 1 --mark call=gate_call --mark returned=gate_return --mark failure=sort_assert_fail \
    "${args[@]}" -- dryer.jpg 2
python3 - "$case_dir" "$root" <<'PY'
import json,sys
from pathlib import Path
case,root=map(Path,sys.argv[1:])
ref=json.loads((root/'capture/verification.json').read_text())
counts=json.loads((case/'m5out/retired-pcs.json').read_text())
assert ref['official_output_match'] and ref['status']=='PASS'
assert counts['failure']==0 and counts['call']==counts['returned']==1, counts
n=ref['first_call']['nblock']
assert f'fallbackSort verified n={n} verb=0' in (case/'work/stdout').read_text()
PY
