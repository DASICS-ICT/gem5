#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
export PYTHONDONTWRITEBYTECODE=1
batch=$(cd "$(dirname "$0")" && pwd)
repo=$(git -C "$batch" rev-parse --show-toplevel)
suite="$repo/tests/test-progs/spec"
ordinary=${V5_SPEC_ROOT:-"$suite"}
work="$batch/spec-a"
if [[ -n ${V5_SOPLEX_TOKEN_REFERENCE:-} ]]; then
    test -s "$V5_SOPLEX_TOKEN_REFERENCE"
fi
mkdir -p "$work/elfs/calculix" "$work/elfs/soplex/private"
build_calculix() {
    make -j4 -C "$suite/riscv-calculix/protected/len-trim" \
        ORDINARY_CASE="$ordinary/riscv-calculix" OUT="$work/elfs/calculix" all
}
build_soplex() {
    local case_path="$suite/riscv-soplex" out="$work/elfs/soplex"
    make -j4 -C "$case_path/protected" \
        ORDINARY_CASE="$ordinary/riscv-soplex" OUT="$out" all perf
}
(
    flock -x 9
    if [[ ! -f "$work/elfs.ready" ]]; then
        build_calculix > "$work/build-calculix.log" 2>&1 & p1=$!
        build_soplex > "$work/build-soplex.log" 2>&1 & p2=$!
        rc=0
        wait "$p1" || { tail -c 1800 "$work/build-calculix.log"; rc=1; }
        wait "$p2" || { tail -c 1800 "$work/build-soplex.log"; rc=1; }
        [[ $rc == 0 ]]
        if [[ -z ${V5_SOPLEX_TOKEN_REFERENCE:-} ]]; then
            python3 -B "$suite/riscv-soplex/protected/run_pair.py" \
                --ordinary-case "$ordinary/riscv-soplex" \
                --elf-dir "$work/elfs/soplex" --batch "$batch/references/soplex"
        fi
        touch "$work/elfs.ready"
    fi
) 9>"$work/build.lock"
case "$1" in
    current) labels=(new-sw new-off new-on) ;;
    old) labels=(old-sw old-hw) ;;
    *) exit 2 ;;
esac
pids=()
for name in calc soplex; do
    for label in "${labels[@]}"; do
        python3 -B "$batch/${name}_case.py" "$label" > "$work/$name-$label.log" 2>&1 &
        pids+=("$!")
    done
done
rc=0
for pid in "${pids[@]}"; do wait "$pid" || rc=1; done
if [[ $rc != 0 ]]; then
    for name in calc soplex; do
        for label in "${labels[@]}"; do
            tail -n 8 "$work/$name-$label.log"
        done
    done
    exit "$rc"
fi
python3 -B "$batch/spec_a_compare.py" "$1"
