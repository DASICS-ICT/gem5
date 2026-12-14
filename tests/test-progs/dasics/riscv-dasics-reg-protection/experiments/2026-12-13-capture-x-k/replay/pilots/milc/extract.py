# SPDX-License-Identifier: BSD-3-Clause
"""Separate the unchanged matrix kernel and instrument its original caller."""

import sys
from pathlib import Path

output = Path(sys.argv[1])
raw = (output / "original.s").read_text()
call = "\tcall\treunit_su3\n"
assert raw.count(call) == 1
(output / "record.s").write_text(raw.replace(call, "\tcall\trecord_su3\n"))
body = raw[
    raw.index("\t.globl\treunit_su3") : raw.index(
        "\t.section\t.rodata.str1.8\n", raw.index("reunit_su3:")
    )
]
assert "\tcall\t" not in body
tail = raw[raw.index("\t.globl\tav_deviation") :]
assert tail.count("\t.bss\n") == 1
assert tail.count('.rodata.cst8,"aM",@progbits,8') == 1
tail = tail.replace('.rodata.cst8,"aM",@progbits,8', '.milc.ro,"a",@progbits')
tail = tail.replace("\t.bss\n", '\t.section .milc.state,"aw",@nobits\n')
header = raw[: raw.index("\t.text\n")]
(output / "body.s").write_text(
    header + '\t.section .milc.body,"ax",@progbits\n' + body + tail
)
