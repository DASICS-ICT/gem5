# SPDX-License-Identifier: BSD-3-Clause
"""Validate replay fidelity, then supply the hardware manifest."""

import argparse
import json
import os
import re
import struct
import subprocess
from pathlib import Path

from elftools.elf.elffile import ELFFile

root = Path(__file__).resolve().parent
repo = next(
    d for d in root.parents if (d / "configs/spec/spec_platform.py").exists()
)
spec = Path(
    os.environ.get(
        "V5_SPEC_ROOT", repo.parent / "gem5-dasics/tests/test-progs/spec"
    )
)
milc = spec / "riscv-milc"
capture = root / "complete"
guest = root / "guest"


def normalized(path):
    with path.open("rb") as stream:
        elf = ELFFile(stream)
        symbols = {
            s.name: s["st_value"]
            for s in elf.get_section_by_name(".symtab").iter_symbols()
        }
        assert symbols["av_deviation"] == symbols["max_deviation"] + 8
        (symbol,) = elf.get_section_by_name(".symtab").get_symbol_by_name(
            "reunit_su3"
        )
        pc, size = symbol["st_value"], symbol["st_size"]

        def data(addr, length):
            (offset,) = elf.address_offsets(addr, length)
            stream.seek(offset)
            return stream.read(length)

        body = bytearray(data(pc, size))
        # Only the addresses of two doubles and the accumulator pair may move.
        for offset, opcode in ((0x18, 7), (0x20, 19), (0x2E, 7)):
            upper, lower = struct.unpack_from("<II", body, offset)
            assert upper & 127 == 23 and lower & 127 == opcode
            assert (upper >> 7) & 31 == (lower >> 15) & 31
            delta = struct.unpack("<i", struct.pack("<I", upper & ~4095))[0]
            lo = struct.unpack("<i", struct.pack("<I", lower))[0] >> 20
            address = pc + offset + delta + lo
            if opcode == 19:
                assert address == symbols["max_deviation"]
            else:
                value = struct.unpack("<d", data(address, 8))[0]
                assert value == (1.0 if offset == 0x18 else 1e-4), value
            struct.pack_into(
                "<II", body, offset, upper & 4095, lower & 0xFFFFF
            )
        return symbols, body


def verify():
    expected = json.loads(
        (milc / "build/run-qemu/test/result.json").read_text()
    )
    assert expected["status"] == "OK" and expected["checked"] == 1
    for name in ("su3imp.out", "su3imp.err"):
        assert (capture / name).read_bytes() == (
            milc / "build/run-qemu/test/01" / name
        ).read_bytes()
    assert (capture / "visits.txt").read_text().splitlines() == [
        "reunit_su3 80000",
        "mult_su3_mat_hwvec 0",
    ]
    for name in ("su3.results", "su3.calls"):
        assert (capture / name).read_bytes() == (
            root / "inputs" / name
        ).read_bytes()
    inputs = (capture / "su3.calls").read_bytes()
    results = (capture / "su3.results").read_bytes()
    assert len(inputs) == 160 * 256 and len(results) == 168 * 256
    assert len({inputs[160 * i : 160 * i + 144] for i in range(256)}) == 256
    for i in range(256):
        assert (
            inputs[160 * i : 160 * i + 144] != results[168 * i : 168 * i + 144]
        )
        assert struct.unpack_from("<q", results, 168 * i + 160)[0] == 0
        if i:
            assert (
                inputs[160 * i + 144 : 160 * i + 160]
                == results[168 * (i - 1) + 144 : 168 * (i - 1) + 160]
            )
    assert results == (guest / "check/su3.results").read_bytes()
    hw = guest / "hw.elf"
    symbols, code = normalized(hw)
    for path in (
        milc / "build/milc.elf",
        capture / "capture.elf",
        guest / "plain.elf",
    ):
        assert normalized(path)[1] == code, path
    body = symbols["reunit_su3"]
    assert body == symbols["__dasics_untrusted_start"]
    assert 0 <= symbols["__dasics_untrusted_end"] - body - len(code) < 8
    assert symbols["__dasics_context_size"] == 512
    frame = symbols["__dasics_context_base"]
    assert frame % 4096 == 0 and symbols["milc_stack_end"] <= frame
    disassembly = subprocess.check_output(
        ["riscv64-linux-gnu-objdump", "-d", "--disassemble=main", hw],
        text=True,
    )
    (site,) = re.findall(
        r"^\s*([a-f0-9]+):\s+[a-f0-9]{8}\s+jal\s+\w+ <milc_gate>$",
        disassembly,
        re.MULTILINE,
    )
    end = int(site, 16) + 4
    print(
        f"Verified 256 distinct calls, {len(code)} bytes of code, {len(results)} result bytes."
    )
    return dict(
        workload="milc",
        mode="immediate",
        guest_policy="architectural default 0/0",
        executable=str(hw),
        argv0=str(hw),
        argv=[],
        guest_cwd=str(guest),
        markers=dict(start=symbols["milc_gate"], end=end, body=body),
        body_range=[body, body + len(code)],
        frame=frame,
        calls=256,
        input_files={"su3.calls": str(capture / "su3.calls")},
        output_references={"su3.results": str(capture / "su3.results")},
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Use Python with assertions enabled")
    parser = argparse.ArgumentParser()
    parser.add_argument("--emit", action="store_true")
    args = parser.parse_args()
    manifest = verify()
    target = root / "manifest.json"
    if args.emit:
        with target.open("x") as f:
            json.dump(manifest, f, indent=4)
            f.write("\n")
    assert manifest == json.loads(target.read_text())
