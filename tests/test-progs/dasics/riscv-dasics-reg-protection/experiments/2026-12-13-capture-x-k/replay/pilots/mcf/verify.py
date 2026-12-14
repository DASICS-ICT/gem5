# SPDX-License-Identifier: BSD-3-Clause
"""Check the two linked replay bodies and publish the simulator manifest."""

import json
import re
import struct
import sys
from pathlib import Path

from elftools.elf.elffile import ELFFile

ROOT = Path(__file__).resolve().parent
OUT, SPEC = map(Path, sys.argv[1:])
elf = OUT / "hw.elf"
with elf.open("rb") as fp:
    app = ELFFile(fp)
    syms = app.get_section_by_name(".symtab")
    symbols = {s.name: int(s["st_value"]) for s in syms.iter_symbols()}

    def word(name):
        (ptr,) = app.address_offsets(symbols[name], 4)
        fp.seek(ptr)
        return int.from_bytes(fp.read(4), "little")

    lo = symbols["__dasics_untrusted_start"]
    hi = symbols["__dasics_untrusted_end"]
    assert lo <= symbols["sort_basket"] < symbols["primal_bea_mpp"] < hi
    assert symbols["__dasics_trusted_end"] == lo
    assert symbols["__dasics_trusted_start"] <= app["e_entry"] < lo
    assert symbols["__dasics_context_size"] == 512
    frame = symbols["__dasics_context_base"]
    assert frame % 4096 == 0
    assert frame + 4096 <= symbols["__mcf_stack_lo"]
    assert symbols["__mcf_stack_hi"] - symbols["__mcf_stack_lo"] == 65536
    bounds = symbols["__mcf_data_lo"], symbols["__mcf_data_hi"]
    assert bounds[1] <= frame and all(x % 8 == 0 for x in bounds)
    for key in (
        "perm",
        "basket",
        "basket_size",
        "group_pos",
        "nr_group",
        "initialize",
        "mcf_result",
    ):
        assert bounds[0] <= symbols[key] < bounds[1]
    for key, value in (
        ("gate_proreg_g", 0xFFF0300B),
        ("gate_proreg_f", 0xFFF0400B),
        ("gate_clr_g", 0x07F0200B),
        ("gate_clr_f", 0x07F0600B),
        ("gate_leave", 0x500B),
        ("gate_call", 0x908B),
    ):
        assert word(key) == value, (key, hex(word(key)))
    assert word("mcf_gate") == 0x8B4022F3
    assert word("gate_return") == 0x88001073
    assert word("mcf_end") == 0x00813083
    assert (
        app.get_section_by_name(".mcf_body").data()
        == (OUT / "plain.body").read_bytes()
    )
    assert not re.search(r"\b(?:gp|tp)\b", (OUT / "hw.asm").read_text())
reference = OUT / "capture/selected.bin"
values = list(struct.iter_unpack("<qq", reference.read_bytes()))
assert len(values) == 256 and len(set(values)) > 1
assert all(0 <= idx < 102404 and cost for idx, cost in values)
assert reference.read_bytes() == (OUT / "replay/selected.bin").read_bytes()
base = SPEC / "build/run-qemu/test"
assert json.loads((base / "result.json").read_text())["status"] == "OK"
assert (base / "01/inp.in").read_bytes() == (
    SPEC / "data/test/input/inp.in"
).read_bytes()
assert (ROOT / "guest").is_dir()
data = dict(
    workload="mcf",
    mode="immediate",
    guest_policy="architectural default 0/0",
    executable=str(elf),
    argv0=str(elf),
    argv=["graph.bin"],
    guest_cwd=str(ROOT / "guest"),
    markers=dict(
        start=symbols["mcf_gate"],
        end=symbols["mcf_end"],
        body=symbols["primal_bea_mpp"],
        jump=symbols["gate_call"],
        return_gate=symbols["gate_return"],
    ),
    body_range=[lo, hi],
    frame=frame,
    calls=256,
    input_files={"graph.bin": str(OUT / "capture/graph.bin")},
    output_references={"selected.bin": str(reference)},
)
with (OUT / "manifest.json").open("x") as stream:
    json.dump(data, stream, indent=2)
    print(file=stream)
print(
    "Verified 256 original pricing calls, graph replay, register policy and ranges"
)
