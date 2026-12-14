# SPDX-License-Identifier: BSD-3-Clause
"""Validate the captured replay without running gem5."""

import json
import struct
from pathlib import Path

from elftools.elf.elffile import ELFFile


def verify():
    here = Path(__file__).resolve().parent
    manifest = json.loads((here / "manifest.json").read_text())
    image = Path(manifest["executable"])
    assert image.parent == here / "guest"
    assert manifest["calls"] == 1
    start, end = manifest["body_range"]
    assert start == manifest["markers"]["body"]
    with image.open("rb") as stream:
        elf = ELFFile(stream)
        assert elf.header.e_type == "ET_EXEC"
        sym = elf.get_section_by_name(".symtab")

        def address(name):
            (s,) = sym.get_symbol_by_name(name)
            return s["st_value"]

        for name in ("trusted", "untrusted"):
            low = address(f"__dasics_{name}_start")
            high = address(f"__dasics_{name}_end")
            assert low < high and low % 8 == high % 8 == 0
            if name == "untrusted":
                assert low <= start < end <= high
            else:
                for k, pc in manifest["markers"].items():
                    if k != "body":
                        assert low <= pc < high
        assert address("__dasics_context_base") == manifest["frame"]
        assert address("__dasics_context_size") == 512
        assert address("__gro_stack_end") <= manifest["frame"]
        assert manifest["frame"] % 4096 == 0
        (offset,) = elf.address_offsets(start, end - start)
        stream.seek(offset)
        assert (
            stream.read(end - start) == (here / "guest/body.bin").read_bytes()
        )
    data = Path(manifest["input_files"]["capture.bin"]).read_bytes()
    lengths = struct.unpack_from("<17I", data)
    assert len(data) == 68 + 4 * sum(lengths)
    assert lengths[1] == 170 and lengths[3] == 8302
    reference = Path(manifest["output_references"]["after.bin"]).read_bytes()
    assert reference == (here / "plain/after.bin").read_bytes()
    read_at, write_at = 68, 0
    for index, n in enumerate(lengths):
        if index in (6, 9, 12, 16):
            changed = sum(
                data[read_at + k : read_at + k + 4]
                != reference[write_at + k : write_at + k + 4]
                for k in range(0, n * 4, 4)
            )
            assert changed
            print(f"arg {index + 1}: {4 * n} bytes, {changed} changed words")
            write_at += 4 * n
        read_at += 4 * n
    assert read_at == len(data) and write_at == len(reference)
    print(f"PASS: {len(reference)} reference bytes, {end-start} body bytes")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    verify()
