#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
batch=$(cd "$(dirname "$0")" && pwd)
repo=$(git -C "$batch" rev-parse --show-toplevel)
gate="$batch/huffman"
bash "$gate/build.sh"
ordinary="${V5_SPEC_ROOT:-$repo/tests/test-progs/spec}/riscv-bzip2"
capture() {
  local dataset=$1 filename=$2 arg=$3 kind=$4
  local out="$batch/huff-input/$dataset"
  mkdir -p "$out"
  (
    cd "$out"
    test ! -e huffman.calls
    ln -s "$ordinary/data/$kind/input/$filename" "$filename"
    timeout --kill-after=20s 900s qemu-riscv64 "$gate/build/bzip2-capture.elf" "$filename" "$arg" >stdout 2>stderr
    cmp stdout "$ordinary/data/test/output/$filename.out"
    test -s huffman.calls
    python3 -B "$batch/huff.py" "$dataset" capture > capture.json
  )
}
capture huff-program input.program 5 all & program=$!
capture huff-dryer dryer.jpg 2 test & dryer=$!
rc=0
wait "$program" || rc=1
wait "$dryer" || rc=1
exit "$rc"
