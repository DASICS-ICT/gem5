# SPDX-License-Identifier: BSD-3-Clause
"""Check that the two gates run identical H.264 machine code and ELF placement."""

import json
import re
import subprocess
from pathlib import Path

from elftools.elf.elffile import ELFFile

D = Path(__file__).resolve().parent
SYMBOLS = (
    "chroma_gate_call",
    "chroma_gate_return",
    "h264_gate",
    "gate_call",
    "gate_return",
    "gate_ret",
    "b_chroma",
    "h_ro",
    "h_ro_end",
    "h_data",
    "h_data_end",
    "h_result",
    "h_result_end",
    "h_stack",
    "h_stack_end",
    "__dasics_context_base",
)


def symbols(file):
    with file.open("rb") as f:
        table = ELFFile(f).get_section_by_name(".symtab")
        return {n: table.get_symbol_by_name(n)[0]["st_value"] for n in SYMBOLS}


def body(file, name):
    text = subprocess.check_output(
        [
            "riscv64-linux-gnu-objdump",
            "-d",
            "--disassemble=" + name,
            str(file),
        ],
        text=True,
    )
    return [
        (r, op)
        for r, op in re.findall(
            r"^\s*[0-9a-f]+:\s+([0-9a-f]+)\s+(\S+)", text, re.M
        )
    ]


soft = D / "guest/sw.elf"
hard = D / "guest/hw.elf"
addresses = symbols(hard)
assert symbols(soft) == addresses
original = body(hard, "OneComponentChromaPrediction4x4")
protected = body(hard, "b_chroma")
assert len(original) == len(protected) and protected == body(soft, "b_chroma")
changed = [
    (i, x[1], y[1])
    for i, (x, y) in enumerate(zip(original, protected))
    if x != y
]
assert (
    len(changed) == 4
    and [x for _, x, _ in changed] == ["auipc", "ld", "auipc", "ld"]
    and all(x == y for _, x, y in changed)
)
out = {
    "identical_protected_instruction_encodings": len(protected),
    "native_differences": changed,
    "paired_layout": {k: hex(v) for k, v in addresses.items()},
}
(D / "layout-check.json").write_text(json.dumps(out, indent=2) + "\n")
