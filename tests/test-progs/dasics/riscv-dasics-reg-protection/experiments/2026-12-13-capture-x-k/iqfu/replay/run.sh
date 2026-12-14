#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Run only against an existing paired baseline with the same guest manifest.
set -euo pipefail
ulimit -c 0
here=$(cd "$(dirname "$0")" && pwd)
common="$here/../../replay"
repo=$(git -C "$here" rev-parse --show-toplevel)
label=${1:?Provide a fresh batch name}
[[ $label =~ ^[a-zA-Z0-9_-]+$ ]] || exit 2
runs=$(cd "$here/../../../../build/runs" && pwd)
ref="$runs/20261213-capture-x-k-01"
for m in C12 C13; do
    test -f "$ref/primary/$m/chroma/verified.json"
    test -f "$ref/checks/attest01/$m/mix/xk.csv"
done
test -f "$ref/chroma/results/charges.csv"
test -f "$runs/20261213-all-scalar-capture-01/test06/limits/checks/guests/mix.elf"
dest="$runs/$label"
mkdir -- "$dest"
cd "$dest"
mkdir model plans logs
cp -R "$common/primary" .
cp "$here/"*.py .
exec > logs/replay.log 2>&1
finish() {
    rc=$?
    printf 'End %s rc=%d\n' "$(date -Is)" "$rc"
    printf '%d\n' "$rc" > logs/replay.exit
}
trap finish EXIT
echo "Start $(date -Is)"
git -C "$repo" archive "$(cat "$common/base-commit")" | tar -x -C model
patch --batch --fuzz=0 -d model -p1 -i "$common/measurement.patch"
patch --batch --fuzz=0 -d model -p1 -i "$here/observe.patch"
python3 -B makeplans.py
make -C model riscv-dasics JOBS="${JOBS:-40}" LOG_DIR="$dest/logs/scons"
bash primary/build.sh
python3 -B smoke.py pair-smoke
IQFU_PLANS="$dest/plans" python3 -B primary/run.py --jobs 2 \
    --versions C12 C13 --workloads chroma
python3 -B verify_parity.py > logs/pair-parity.log
python3 -B analyze.py
python3 -B validate_prediction.py > logs/prediction.log
python3 -B extract.py . tables
for file in "$here"/../tables/*.csv; do
    cmp "$file" "tables/${file##*/}"
done
echo "All IQ/FU tables reproduced."
