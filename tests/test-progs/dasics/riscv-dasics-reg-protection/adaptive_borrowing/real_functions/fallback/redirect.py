# SPDX-License-Identifier: BSD-3-Clause
"""Retarget the trusted call and the protected body's read-only GOT references."""

import argparse
import struct

from elftools.elf.elffile import ELFFile

CALL_PLT = 19
GOT_HI20 = 20
PCREL_HI20 = 23


def redirect(path, mode):
    with open(path, "r+b") as obj:
        elf = ELFFile(obj)
        if elf.elfclass != 64 or not elf.little_endian:
            raise ValueError("Expected a little-endian ELF64 object")
        relocs = elf.get_section_by_name(".rela.text")
        syms = elf.get_section(relocs["sh_link"])
        changes = []
        for i, reloc in enumerate(relocs.iter_relocations()):
            sym = reloc["r_info_sym"]
            name = syms.get_symbol(sym).name
            kind = reloc["r_info_type"]
            if (
                mode == "trusted"
                and name == "fallbackSort"
                and kind == CALL_PLT
            ):
                (wrapper,) = (
                    j
                    for j, s in enumerate(syms.iter_symbols())
                    if s.name == "sort_redirect"
                )
                changes.append((i, wrapper, CALL_PLT))
            elif mode == "body" and kind == GOT_HI20:
                if name not in ("stderr", "__stack_chk_guard"):
                    raise ValueError(f"Unexpected protected GOT symbol {name}")
                changes.append((i, sym, PCREL_HI20))
        if not changes or (mode == "trusted" and len(changes) != 2):
            raise ValueError(f"Unexpected {mode} relocations in {path}")
        for i, sym, kind in changes:
            # ELF64 Rela stores r_info immediately after the 64-bit offset.
            obj.seek(relocs["sh_offset"] + i * relocs["sh_entsize"] + 8)
            obj.write(struct.pack("<Q", (sym << 32) | kind))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("trusted", "body"))
    parser.add_argument("object")
    args = parser.parse_args()
    redirect(args.object, args.mode)
