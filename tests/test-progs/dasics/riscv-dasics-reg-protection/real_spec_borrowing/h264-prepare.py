# SPDX-License-Identifier: BSD-3-Clause
"""Generate the private H.264 code from a locally supplied SPEC installation."""

import re
import subprocess
import sys
from pathlib import Path

from elftools.elf.elffile import ELFFile


def assembly(case, filename, flags):
    return subprocess.check_output(
        [
            "riscv64-linux-gnu-gcc",
            *flags,
            "-S",
            str(case / "src" / filename),
            "-o",
            "-",
        ],
        text=True,
    )


def function(code, name):
    match = re.search(rf"(?ms)^{name}:.*?^\s*\.size\s+{name}\s*,[^\n]*", code)
    if not match:
        raise ValueError(
            f"Missing function {name} in locally compiled assembly"
        )
    return match.group()


def private_got(body, expected, prefix="h_got_"):
    # All private pointers must come from the allowed guest-data view.
    targets = set()

    def redirect(match):
        reg, name = match.groups()
        targets.add(name)
        return f"1: auipc {reg},%pcrel_hi({prefix}{name})\n\tld {reg},%pcrel_lo(1b)({reg})"

    body = re.sub(r"(?m)^\s*la\s+(\w+),(\w+)\s*$", redirect, body)
    if targets != set(expected.split()):
        raise ValueError(f"Unexpected global references: {targets}")
    table = "".join(f"{prefix}{n}: .quad h_{n}\n" for n in sorted(targets))
    return body, table


def scan_tables(case):
    # Resolve the two local tables against the ordinary ELF produced by the
    # same compiler and flags as the protected function.
    with (case / "build/h264ref.elf").open("rb") as stream:
        elf = ELFFile(stream)
        symbols = elf.get_section_by_name(".symtab")
        data = bytearray()
        for name in ("FIELD_SCAN", "SNGL_SCAN"):
            candidates = symbols.get_symbol_by_name(name) or ()
            symbol = next(s for s in candidates if s["st_size"] == 32)
            sec = elf.get_section(symbol["st_shndx"])
            offset = symbol["st_value"] - sec["sh_addr"]
            data.extend(sec.data()[offset : offset + 32])
        return data


def prepare(case, dest, flags):
    code_header = '.section .h264.body,"ax"\n.align 1\n'
    ro_header = '.section .h264.ro,"a"\n.align 3\n'
    if dest.parent.name == "h264-dct":
        name = "b_h264_dct"
        block = assembly(case, "block.c", flags)
        body = function(block, "dct_luma_16x16").replace(
            "dct_luma_16x16", name
        )
        sign = re.sub(
            r"\bsign\b",
            "b_h264_sign",
            function(assembly(case, "mv-search.c", flags), "sign"),
        )
        (dest / "sign.S").write_text(
            '.section .h264.sign,"ax"\n.align 1\n.global b_h264_sign\n.type b_h264_sign,@function\n'
            + sign
            + "\n"
        )
        body = body.replace("sign@plt", "b_h264_sign").replace(
            "__stack_chk_fail@plt", "b_h264_fail"
        )
        body, table = private_got(
            body,
            "img input enc_picture imgY_org mb_adaptive __stack_chk_guard "
            "InvLevelScale4x4Luma_Intra LevelScale4x4Luma_Intra LevelOffset4x4Luma_Intra",
        )
        assert re.search(
            r"\.set\s+\.LANCHOR0,. \+ 0.*?FIELD_SCAN:.*?SNGL_SCAN:",
            block,
            re.S,
        )
        body = (
            body.replace(".LANCHOR0", "h_scan")
            + "\n.global b_h264_fail\nb_h264_fail: ebreak"
        )
        ro_header += (
            "h_scan: .byte "
            + ",".join(map(str, scan_tables(case)))
            + "\n.align 3\n"
        )
    else:
        name = "b_h264_dist"
        image = assembly(case, "image.c", flags)
        body = function(image, "find_distortion").replace(
            "find_distortion", name
        )
        body, table = private_got(
            body,
            "img input imgY_org imgY_com imgUV_org imgUV_com imgY_org_frm imgUV_org_frm snr",
            prefix="g_",
        )
        # GCC addresses enc_picture relative to a local anchor. Verify its
        # layout before redirecting that load to the guest data view.
        assert re.search(
            r"(?s)\.set\s+\.LANCHOR0,. \+ 0.{0,210}last_P_no_fld:\s*\.zero\s+8.{0,150}last_P_no:\s*\.zero\s+8.{0,150}enc_picture:",
            image,
        )
        body = body.replace(".LANCHOR0+16", "h_enc_picture")
        assert ".LANCHOR" not in body
        image, count = re.subn(
            r"(?m)^\s*call\s+find_distortion\s*$",
            "\n\tcall h264_wrapper",
            image,
        )
        assert count == 2
        (dest / "image-wrapped.S").write_text(
            image.replace(
                "\nfind_distortion:",
                "\n.global official_dist\nofficial_dist:\nfind_distortion:",
            )
        )
    (dest / "body.S").write_text(
        code_header
        + f".global {name}\n.type {name},@function\n"
        + body
        + "\n"
        + ro_header
        + table
    )


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(), Path.cwd() / "guest", sys.argv[2:])
