#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
repo=${GEM5_REPO_DIR:?Set GEM5_REPO_DIR to the gem5 checkout}
src="$repo/tests/test-progs/dasics/riscv-dasics-reg-protection"
app="${V5_SPEC_ROOT:?Set V5_SPEC_ROOT to the local SPEC case directory}/riscv-h264ref"
if [[ ! -f "$app/build/objects/src/macroblock.o" ]]; then
    echo "Build the ordinary riscv-h264ref objects before preparing the protected case" >&2
    exit 1
fi
flags=(-O2 -fsigned-char -DSPEC_CPU -DNDEBUG -D_FILE_OFFSET_BITS=64 -DSPEC_CPU_LP64 -static -march=rv64gc -mabi=lp64d)
mkdir -p guest
python3 generate.py "$src" "$app" "${flags[@]}"
cc=riscv64-linux-gnu-gcc
"$cc" "${flags[@]}" -c guest/macroblock.S -o guest/macroblock.o
"$cc" "${flags[@]}" -c guest/body.S -o guest/body.o
# Keep the measured instruction addresses independent of host collation rules.
object_names=(
    annexb biariencode block cabac configfile
    context_ini decoder explicit_gop fast_me filehandle
    fmo header image intrarefresh leaky_bucket
    lencod loopFilter mb_access mbuffer memalloc
    mv-search nal nalucommon nalu output
    parsetcommon parset q_matrix q_offsets ratectl
    rdopt_coding_state rdopt rdpicdecision refbuf rtp
    sei slice specrand transform8x8 vlc weighted_prediction
)
objs=()
for name in "${object_names[@]}"; do
    objs+=("$app/build/objects/src/$name.o")
done
function build_policy() {
    local policy="$1" software=0
    local defs=()
    case "$policy" in
        sw) software=1;;
        ref) defs=(-DGOLD);;
        plain) defs=(-DPLAIN);;
    esac
    "$cc" "${flags[@]}" -I"$app/src" "${defs[@]}" -S view.c -o "guest/view-$policy.S"
    if [[ $policy == hw || $policy == sw ]]; then
        python3 - "guest/view-$policy.S" <<'PY'
import re,sys
from pathlib import Path
p=Path(sys.argv[1])
s,n=re.subn(r'(?m)^(\s*call\s+h264_gate(?:@plt)?)$',r'\n.globl chroma_gate_call\nchroma_gate_call:\n\1\n.globl chroma_gate_return\nchroma_gate_return:',p.read_text())
assert n==1
p.write_text(s)
PY
    fi
    "$cc" "${flags[@]}" -c "guest/view-$policy.S" -o "guest/view-$policy.o"
    "$cc" "${flags[@]}" -I"$repo/tests/test-progs/dasics/riscv-dasics-printf" -I"$src/src" -DSOFTWARE_REGS="$software" -c gate.S -o "guest/gate-$policy.o"
    "$cc" "${flags[@]}" -Wl,-T,layout.ld -o "guest/$policy.elf" "${objs[@]}" guest/macroblock.o "guest/view-$policy.o" "guest/gate-$policy.o" guest/body.o -lm
}
pids=()
for mode in sw hw ref plain; do build_policy "$mode" & pids+=($!); done
for p in "${pids[@]}"; do wait "$p"; done
python3 check-layout.py
python3 prep-work.py ref plain
runq() { (cd "$1/work" && qemu-riscv64 "../../guest/$1.elf" -d foreman_test_encoder_baseline.cfg > qemu.log 2>&1); }
runq ref & qr=$!
runq plain & qp=$!
wait "$qr"; wait "$qp"
cmp ref/work/chroma-outputs.bin plain/work/chroma-outputs.bin
test "$(stat -c %s ref/work/chroma-outputs.bin)" == 16384
