#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"/..
home="$PWD"
dest="$home/checks/$1"
mkdir "$dest"
src="$home/model/tests/test-progs/dasics/riscv-dasics-save-prefix"
read -ra inc <<< "$(/usr/bin/python3-config --includes)"
(
    cd model
    /usr/bin/g++ -O1 -shared -fPIC -std=c++20 -DTRACING_ON=1 -Ibuild/RISCV_DASICS -Isrc -Iinclude -Iext -Iext/pybind11/include -Iext/softfloat -Iext/fputils/include "${inc[@]}" "$src/regressions/retained/probe.cc" -o "$dest/probe.so"
)
one() (
    local stage="$1" quota="$2"
    local path="$dest/$stage-$quota"
    mkdir "$path"
    ln -s "$dest/probe.so" "$path/probe.so"
    ln -s "$home/checks/functional/nonbranch/checks/mix.elf" "$path/mix.elf"
    export XK_RELEASE="$stage" XK_K="$quota" XK_X=0
    for mode in reference redirect; do
        cfg="$src/src/config.py"
        if [[ "$mode" == redirect ]]; then cfg="$src/regressions/retained/config.py"; fi
        mkdir "$path/$mode"
        export XK_LOG="$path/$mode/xk.csv"
        timeout 90s "$home/model/build/RISCV_DASICS/gem5.opt" --listener-mode=off --outdir="$path/$mode" --debug-flags=O3RegPressure,FreeList,Commit,IQ --debug-file=trace.gz "$cfg" --float-regs 48 --max-pending-borrows 0 0 "$path/mix.elf" > "$path/$mode.log" 2>&1
        grep -F '[OK] DASICS register protection: normal' "$path/$mode.log"
    done
    python3 -B audit.py "$path/redirect" > "$path/timing.txt"
    if [[ "$quota" == unlimited ]]; then
        python3 -B -c 'import runpy,sys,pathlib; runpy.run_path(sys.argv[1])["check"](pathlib.Path(sys.argv[2]),"riscv64-linux-gnu-nm")' "$src/regressions/retained/check.py" "$path"
    fi
)
pids=()
for stage in capture retire; do
    for quota in unlimited 3; do
        one "$stage" "$quota" &
        pids+=($!)
    done
done
rc=0
for p in "${pids[@]}"; do wait "$p" || rc=1; done
exit "$rc"
