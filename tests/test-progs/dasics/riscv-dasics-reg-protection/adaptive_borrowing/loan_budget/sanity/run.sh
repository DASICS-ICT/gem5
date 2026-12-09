#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
batch=$(dirname "$here")
export GEM5_REPO_DIR
GEM5_REPO_DIR=${GEM5_REPO_DIR:-$(git -C "$here" rev-parse --show-toplevel)}
src="$GEM5_REPO_DIR/tests/test-progs/dasics/riscv-dasics-reg-protection/src"
cd "$here"
bash "$batch/observe/build.sh" "$batch/model"
test -r "$batch/observe/observer.so"
bash "$batch/model-src/check-counter.sh"
for scenario in mixed rollback; do
    guest="$here/budget.S"
    if [[ $scenario == rollback ]]; then guest="$here/rollback.S"; fi
    riscv64-linux-gnu-gcc -march=rv64imafdc_zicsr -mabi=lp64d -nostdlib -nostartfiles -static -no-pie -Wl,--build-id=none \
        -I"$src" -Wl,-T,"$src/link.ld" -o "$here/$scenario.elf" "$guest"
done
run() (
    scenario=$1 limit=$2
    dir="$here/$scenario-$limit"
    mkdir -p -- "$dir"
    export SANITY_BUDGET=$limit DASICS_BUDGET_EVENTS="$dir/budget-events.csv"
    printf 'Started %s %s K=%s\n' "$(date -Is)" "$scenario" "$limit"
    set +e
    timeout 90s "$batch/model/build/RISCV_DASICS/gem5.opt" --listener-mode=off --outdir="$dir/m5out" \
        --debug-flags=O3RegPressure,Commit,Rename,FreeList --debug-file=trace.gz \
        "$here/config.py" "$here/$scenario.elf" >"$dir/gem5.log" 2>&1
    rc=$?
    set -e
    if (( rc == 0 )) && ! rg -q '\[OK\] DASICS register protection' "$dir/gem5.log"; then rc=1; fi
    printf '%s\n' "$rc" > "$dir/run.exit"
    printf 'Finished %s %s K=%s rc=%s\n' "$(date -Is)" "$scenario" "$limit" "$rc"
    return "$rc"
)
jobs=()
for k in 0 1 -1; do run mixed "$k" & jobs+=($!); done
for k in 1 -1; do run rollback "$k" & jobs+=($!); done
rc=0
for job in "${jobs[@]}"; do wait "$job" || rc=1; done
if ((rc)); then exit "$rc"; fi
python3 -B "$here/check.py" "$here"
