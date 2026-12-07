#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Relink the real motion search and its callees against an isolated data view."""

import os
import re
import subprocess as sp
from pathlib import Path

HERE = Path(__file__).resolve().parent
GUEST = HERE / "guest"
FLAGS = [
    "-O2",
    "-fsigned-char",
    "-DSPEC_CPU",
    "-DNDEBUG",
    "-D_FILE_OFFSET_BITS=64",
    "-DSPEC_CPU_LP64",
    "-static",
    "-march=rv64gc",
    "-mabi=lp64d",
]
CC = "riscv64-linux-gnu-gcc"
NAMES = {
    "mv-search": [
        "SetupFastFullPelSearch",
        "SetMotionVectorPredictor",
        "SetupLargerBlocks",
    ],
    "mb_access": ["getLuma4x4Neighbour", "getNonAffNeighbour"],
    "refbuf": ["FastLine16Y_11", "UMVLine16Y_11"],
}
ALL = {n for funcs in NAMES.values() for n in funcs}
DATA = set(
    "img input listX active_pps enc_picture imgY_org __stack_chk_guard pred_SAD_space "
    "all_mincost all_bwmincost FME_blocktype".split()
)
ORIGINAL = "BlockSAD search_setup_done search_center_x search_center_y pos_00 max_search_range PelYline_11".split()
ANCHOR = ORIGINAL + ["spiral_search_x", "spiral_search_y", "byte_abs"]


def compile_(source, target):
    sp.run([CC, *FLAGS, "-c", source, "-o", target], check=True)


def code(unit, src, name):
    fragment = re.search(
        rf"(?ms)^{name}:.*?^\s*\.size\s+{name},[^\n]+", src
    ).group()
    dst = "b_" + name
    fragment = re.sub(rf"\b{name}\b", dst, fragment)

    def call(match):
        op, target = match.groups()
        if target in ALL or target == "memcpy":
            target = "b_" + target
        elif target in ("error", "getAffNeighbour", "__stack_chk_fail"):
            # Negative macroblock indices and MBAFF are excluded by the data-view contract.
            target = "b_setup_unsupported"
        else:
            raise RuntimeError(f"Unexpected call in {name}: {target}")
        return f"\t{op}\t{target}"

    fragment = re.sub(r"(?m)^\s*(call|tail)\s+(\w+)(?:@plt)?$", call, fragment)
    slots = {}

    def global_load(match):
        reg, target = match.groups()
        if target not in ALL and target not in DATA:
            raise RuntimeError(
                f"Unexpected data reference in {name}: {target}"
            )
        tag = slots.setdefault(target, ".Lslot_" + target)
        return f"1:\tauipc {reg},%pcrel_hi({tag})\n\tld {reg},%pcrel_lo(1b)({reg})"

    fragment = re.sub(r"(?m)^\s*la\s+(\w+),(\w+)$", global_load, fragment)
    if unit in ("mv-search", "refbuf"):
        fragment = fragment.replace(
            ".LANCHOR0", "b_mv_anchor" if unit == "mv-search" else "b_line"
        )
    if unit == "mb_access":
        fragment = fragment.replace(".LC0", "b_setup_error_msg")
    section = (
        ".h264.body" if name == "SetupFastFullPelSearch" else ".h264.sign"
    )
    return (
        f'.option norelax\n.section {section},"ax"\n.balign 2\n.globl {dst}\n.type {dst},@function\n'
        + fragment
        + '\n.section .h264.ro,"a"\n.balign 8\n'
        + "".join(
            f"{tag}: .quad b_{target}\n" for target, tag in slots.items()
        )
        + '.section .note.GNU-stack,"",@progbits\n'
    )


def objcopy_libc():
    libc = sp.check_output([CC, "-print-file-name=libc.a"], text=True).strip()
    symbols = set()
    sources = []
    for name in ["memcpy", "wordcopy"]:
        src = GUEST / f"{name}-in.o"
        src.write_bytes(
            sp.check_output(["riscv64-linux-gnu-ar", "p", libc, name + ".o"])
        )
        output = sp.check_output(
            ["riscv64-linux-gnu-nm", "-g", str(src)], text=True
        )
        symbols.update(l.split()[-1] for l in output.splitlines() if l.split())
        sources.append((name, src))
    assert symbols == {
        "memcpy",
        "_wordcopy_fwd_aligned",
        "_wordcopy_fwd_dest_aligned",
        "_wordcopy_bwd_aligned",
        "_wordcopy_bwd_dest_aligned",
    }
    private = []
    for name, src in sources:
        out = GUEST / f"b_libc_{name}.o"
        opts = [
            "--rename-section",
            ".text=.h264.sign",
            "--rename-section",
            ".rodata=.h264.ro",
        ]
        for sym in sorted(symbols):
            opts.extend(["--redefine-sym", f"{sym}=b_{sym}"])
        sp.run(["riscv64-linux-gnu-objcopy", *opts, src, out], check=True)
        private.append(out)
    return private


def main():
    GUEST.mkdir(exist_ok=True)
    spec = Path(os.environ["V5_SPEC_ROOT"]) / "riscv-h264ref"
    objects = []
    for unit, names in NAMES.items():
        assembly = GUEST / (unit + ".c.S")
        sp.run(
            [CC, *FLAGS, "-S", spec / "src" / (unit + ".c"), "-o", assembly],
            check=True,
        )
        src = assembly.read_text()
        if unit == "mv-search":
            base = src.index(".set\t.LANCHOR0,. + 0")
            slots = re.findall(r"(?m)^(\w+):\n\s*\.zero\s+(\d+)", src[base:])[
                : len(ANCHOR)
            ]
            assert slots == [(n, "8") for n in ANCHOR], slots
            wrap, count = re.subn(
                r"(?m)^(\s*call\s+)SetupFastFullPelSearch$",
                r"\g<1>setup_wrapper",
                src,
            )
            assert count == 1
            wrap += "".join(
                f"\n.globl src_{n}\n.set src_{n},{n}\n" for n in ORIGINAL
            )
            (GUEST / "mv-wrapped.S").write_text(wrap)
            compile_(GUEST / "mv-wrapped.S", GUEST / "mv-wrapped.o")
        for n in names:
            body = GUEST / f"b_{n}.S"
            body.write_text(code(unit, src, n))
            out = body.with_suffix(".o")
            compile_(body, out)
            objects.append(out)
    stop = GUEST / "b_unsupported.S"
    stop.write_text(
        '.section .h264.sign,"ax"\n.balign 2\n.globl b_setup_unsupported\n'
        'b_setup_unsupported: ebreak\n.section .h264.ro,"a"\n.globl b_setup_error_msg\n'
        'b_setup_error_msg: .byte 0\n.section .note.GNU-stack,"",@progbits\n'
    )
    compile_(stop, stop.with_suffix(".o"))
    objects.append(stop.with_suffix(".o"))
    objects.extend(objcopy_libc())
    (GUEST / "inputs.txt").write_text(
        "".join(str(o.relative_to(HERE)) + "\n" for o in objects)
    )


if __name__ == "__main__":
    main()
