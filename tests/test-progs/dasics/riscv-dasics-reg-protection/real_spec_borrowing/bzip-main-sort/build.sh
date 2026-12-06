#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
bz="${V5_SPEC_ROOT:-$repo/tests/test-progs/spec}/riscv-bzip2"
t="$repo/tests/test-progs/dasics"
cd "$here"
mkdir -p build
cc=riscv64-linux-gnu-gcc
ld=riscv64-linux-gnu-ld
obj=riscv64-linux-gnu-objcopy
cflags=(-O2 -g -DSPEC_CPU -DNDEBUG -D_FILE_OFFSET_BITS=64 -DSPEC_CPU_LP64 -static -march=rv64gc -mabi=lp64d)
"$ld" -r -u sort_redirect "$bz/build/objects/src/blocksort.o" -o build/app-blocksort.o
python3 -B redirect.py trusted build/app-blocksort.o
cp "$bz/build/objects/src/blocksort.o" build/body-base.o
python3 -B redirect.py body build/body-base.o
"$obj" --strip-debug --remove-section=.eh_frame \
    --redefine-sym=mainSort=b_main_sort --globalize-symbol=b_main_sort \
    --redefine-sym=BZ2_blockSort=b_outer_blocksort \
    --redefine-sym=BZ2_bz__AssertH__fail=sort_assert_fail \
    --redefine-sym=__fprintf_chk=sort_print_fail --redefine-sym=fwrite=sort_write_fail \
    --redefine-sym=__stack_chk_guard=b_guard_slot --redefine-sym=stderr=b_stderr_slot \
    --redefine-sym=__stack_chk_fail=sort_guard_fail --redefine-sym=memset=b_sort_memset \
    --rename-section=.text=.dasics.sort.body --rename-section=.rodata=.dasics.sort.ro \
    --rename-section=.rodata.str1.8=.dasics.sort.str build/body-base.o build/body.o
ar=riscv64-linux-gnu-ar
"$ar" p "$("$cc" -print-file-name=libc.a)" memset.o >build/memset-raw.o
"$obj" --redefine-sym=memset=b_sort_memset --rename-section=.text=.dasics.sort.memset \
   build/memset-raw.o build/memset.o
python3 -B - "$bz/src/bzlib.c" build/bzlib-tail.c <<'PY'
from pathlib import Path
import sys
s=Path(sys.argv[1]).read_text()
import re
# Round the allocation up to two 32-bit words for the eight-byte bound.
s,n=re.subn(r"(BZALLOC\s*\(\s*)65537(?=\s*\*\s*sizeof\(UInt32\))",r"\g<1>65538",s)
if n != 1:
    raise ValueError("Expected one frequency-table allocation")
Path(sys.argv[2]).write_text(s)
PY
"$cc" "${cflags[@]}" -I"$bz/src" -c build/bzlib-tail.c -o build/bzlib.o
objs=()
for f in "$bz"/build/objects/src/*.o; do
   case "$(basename "$f")" in blocksort.o) objs+=(build/app-blocksort.o);; bzlib.o) objs+=(build/bzlib.o);; *) objs+=("$f");; esac
done
for mode in hw sw; do
   sw=0; [[ $mode != sw ]] || sw=1
   "$cc" "${cflags[@]}" -I"$t/riscv-dasics-printf" -I"$t/riscv-dasics-reg-protection/src" -DSOFTWARE_REGS=$sw \
     "${objs[@]}" sort_redirect.c gate.S build/body.o build/memset.o -Wl,-T,layout.ld -lm -o "build/$mode.elf"
done
