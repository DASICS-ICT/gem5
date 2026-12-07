# SPDX-License-Identifier: BSD-3-Clause
"""Resolve the stack guard through the protected function's private GOT slot."""

import argparse
import struct
from pathlib import Path

from elftools.elf.elffile import ELFFile

GOT_HI20 = 20
PCREL_HI20 = 23


def isolate_guard(path):
    with path.open("r+b") as stream:
        elf = ELFFile(stream)
        if (elf.elfclass, elf.little_endian, elf["e_machine"]) != (
            64,
            True,
            "EM_RISCV",
        ):
            raise ValueError("Expected a little-endian RV64 object")
        rels = elf.get_section_by_name(".rela.text")
        symbols = elf.get_section(rels["sh_link"])
        offsets = []
        for index, reloc in enumerate(rels.iter_relocations()):
            if reloc["r_info_type"] == GOT_HI20:
                sym = reloc["r_info_sym"]
                if (
                    symbols.get_symbol(sym).name != "__stack_chk_guard"
                    or reloc["r_addend"]
                ):
                    raise ValueError(
                        "Unexpected GOT reference in Huffman object"
                    )
                offsets.append((index, sym))
        if len(offsets) != 2:
            raise ValueError(
                "Expected two stack guard relocations in Huffman object"
            )
        for index, sym in offsets:
            # ELF64 Rela.r_info follows the 64-bit offset.
            stream.seek(rels["sh_offset"] + index * rels["sh_entsize"] + 8)
            stream.write(struct.pack("<Q", (sym << 32) | PCREL_HI20))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("object", type=Path)
    isolate_guard(parser.parse_args().object)
