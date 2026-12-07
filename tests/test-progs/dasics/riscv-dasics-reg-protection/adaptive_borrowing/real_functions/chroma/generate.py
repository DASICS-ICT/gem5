# SPDX-License-Identifier: BSD-3-Clause
"""Extract the measured leaf from a locally supplied SPEC installation."""

import re
import runpy
import sys
from pathlib import Path

test, app = map(Path, sys.argv[1:3])
helpers = runpy.run_path(str(test / "real_spec_borrowing/h264-prepare.py"))
official = "OneComponentChromaPrediction4x4"
assembly = helpers["assembly"](app, "macroblock.c", sys.argv[3:])
body = helpers["function"](assembly, official).replace(official, "b_chroma")
body, pointers = helpers["private_got"](body, "img listX")
if re.search(r"(?m)^\s*(call|tail)\s", body):
    raise ValueError("Expected a leaf with no direct calls")
Path("guest/body.S").write_text(
    '.section .h264.body,"ax"\n.align 1\n.globl b_chroma\n.type b_chroma,@function\n'
    + body
    + '\n.section .h264.ro,"a"\n.align 3\n'
    + pointers
)
# GCC emits both calls and tail calls to the local function within this unit.
assembly, count = re.subn(
    r"(?m)^(\s*(?:call|tail)\s+)" + official + r"(@plt)?\s*$",
    r"\1chroma_wrapper",
    assembly,
)
if count != 4:
    raise ValueError(f"Expected four compiled call sites, found {count}")
assembly = assembly.replace(
    official + ":",
    "\n.globl official_chroma\nofficial_chroma:\n" + official + ":",
    1,
)
Path("guest/macroblock.S").write_text(assembly)
