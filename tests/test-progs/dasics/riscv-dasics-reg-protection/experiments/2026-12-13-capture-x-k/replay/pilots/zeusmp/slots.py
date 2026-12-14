# SPDX-License-Identifier: BSD-3-Clause
"""Resolve only the three GOT slots read by the unchanged Fortran body."""

import re
import subprocess
from pathlib import Path


def disassemble(elf):
    return subprocess.check_output(
        ["riscv64-linux-gnu-objdump", "-d", "--disassemble=avisc_", elf],
        text=True,
    )


def slots(elf):
    asm = disassemble(elf)
    targets = re.findall(
        r"\bld\s+.*?# ([0-9a-f]+) <_GLOBAL_OFFSET_TABLE_", asm
    )
    assert len(targets) == 4 and targets[1] == targets[3], targets
    assert len(set(targets)) == 3
    assert "(gp)" not in asm and "(tp)" not in asm
    return [int(t, 16) for t in targets[:3]]


if __name__ == "__main__":
    for label, address in zip(
        ("ROOT", "GRID", "FIELD"), slots("guest/layout.elf")
    ):
        print(f"-D{label}_SLOT={address:#x}")
