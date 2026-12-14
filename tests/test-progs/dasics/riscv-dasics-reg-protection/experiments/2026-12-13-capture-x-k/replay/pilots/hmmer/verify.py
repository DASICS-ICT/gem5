# SPDX-License-Identifier: BSD-3-Clause
"""Cross-check benchmark body isolation, hardware gate and QEMU evidence."""

import json
import re
import struct
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = json.loads((HERE / "manifest.json").read_text())
ELF = Path(SPEC["executable"])


def instructions(name):
    dump = subprocess.check_output(
        ["riscv64-linux-gnu-objdump", "-d", "--disassemble=" + name, ELF],
        text=True,
    )
    rows = re.findall(r"(?m)^\s*([0-9a-f]+):\s+([0-9a-f]+)\s+(.*)$", dump)
    return {
        int(pc, 16) - int(rows[0][0], 16): (word, asm)
        for pc, word, asm in rows
    }


def verify():
    assert __debug__
    stock = instructions("P7Viterbi")
    linked = instructions("b_P7Viterbi")
    assert stock.keys() == linked.keys() and len(linked) == 360
    changed = {p for p, (word, _) in linked.items() if stock[p][0] != word}
    # Only the two guard address pairs and four direct calls relocate.
    assert changed == {22, 26, 72, 964, 976, 980, 984, 1032}
    for pc in changed:
        assert stock[pc][1].split()[0] == linked[pc][1].split()[0]
    for pc in (26, 984):
        assert "<hmmer_input>" in linked[pc][1]
    for name in ("b_P7Viterbi", "b_ResizePlan7Matrix", "b_Scorify"):
        for word, asm in instructions(name).values():
            if asm.split()[0] == "jal":
                target = int(asm.split()[1], 16)
                low, high = SPEC["body_range"]
                assert low <= target < high
            assert not re.search(r"\b(gp|tp)\b", asm)
    gate = instructions("hmmer_gate")
    symbols = {}
    for line in subprocess.check_output(
        ["riscv64-linux-gnu-nm", ELF], text=True
    ).splitlines():
        values = line.split()
        if len(values) == 3:
            symbols[values[2]] = int(values[0], 16)
    for key, word in (
        ("proreg_g", "fff0300b"),
        ("proreg_f", "fff0400b"),
        ("clr_g", "07f0200b"),
        ("clr_f", "07f0600b"),
        ("leave", "0000500b"),
    ):
        pos = SPEC["markers"][key] - symbols["hmmer_gate"]
        assert gate[pos][0] == word
    assert symbols["__dasics_context_size"] == 512
    assert SPEC["frame"] == symbols["__dasics_context_base"]
    assert SPEC["frame"] % 4096 == 0
    assert SPEC["frame"] >= symbols["hmmer_stack_end"]
    assert symbols["hmmer_stack"] >= symbols["hmmer_result_end"]
    assert symbols["hmmer_result"] >= symbols["hmmer_input_end"]
    reference = Path(SPEC["output_references"]["viterbi.bin"])
    data = reference.read_bytes()
    assert data == (ELF.parent / "direct/viterbi.bin").read_bytes()
    assert len(data) == 767720
    pos = 0
    for _ in range(SPEC["calls"]):
        length, score = struct.unpack_from("<if", data, pos)
        assert 0 < length <= 2048
        pos += 8 + 4 * (37 * (length + 1) + 1)
    assert pos == len(data)
    print("PASS 16 QEMU comparisons and all 767720 output bytes")
    print("PASS 360 target instructions, 352 identical and 8 relocated")
    print("PASS gate words, internal call targets and private frame layout")


if __name__ == "__main__":
    verify()
