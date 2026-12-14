# SPDX-License-Identifier: BSD-3-Clause
"""Create a standalone guest with the exact measured GROMACS kernel bytes."""

import io
import json
import os
import struct
import subprocess
from pathlib import Path

from elftools.elf.elffile import ELFFile

HERE = Path(__file__).resolve().parent
CASE = Path(os.environ["GROMACS"])
REG = HERE.parents[4]
SOURCE = CASE / "build/gromacs.elf"
MARK = {
    "start": "gate_start",
    "end": "gate_end",
    "body": "inl1130_",
    "jump": "gate_call",
    "return_gate": "gate_return",
    "ret": "gate_ret",
}


class Image:
    def __init__(self, path):
        self.elf = ELFFile(io.BytesIO(path.read_bytes()))
        self.sym = self.elf.get_section_by_name(".symtab")

    def symbol(self, label):
        (entry,) = self.sym.get_symbol_by_name(label)
        return entry["st_value"], entry["st_size"]

    def get(self, addr, size):
        (offset,) = self.elf.address_offsets(addr, size)
        self.elf.stream.seek(offset)
        data = self.elf.stream.read(size)
        assert len(data) == size
        return data


def main():
    os.chdir(HERE)
    orig = Image(SOURCE)
    addr, size = orig.symbol("inl1130_")
    assert (addr, size) == (0x3D2EA, 0x792)
    body = orig.get(addr, size)
    literals = bytearray(120)
    reference = Image(HERE / "reference/capture.elf")
    assert reference.symbol("inl1130_") == (addr, size)
    wrapped = bytearray(reference.get(addr, size))
    for position, constant, expected in (
        (0x3D3B2, 0xFBE44, 1.0),
        (0x3D62C, 0xFBE80, 6.0),
        (0x3D640, 0xFBEB0, 12.0),
    ):
        offset = position - addr
        for source, view in ((orig, body), (reference, wrapped)):
            up, low = struct.unpack_from("<Ii", view, offset)
            assert up & 127 == 0x17
            target = position + (up & ~4095) + (low >> 20)
            assert source.get(target, 4) == struct.pack("<f", expected)
            if source is orig:
                assert target == constant
        # The wrapper only shifts the three constant-load displacements.
        word = struct.unpack_from("<I", body, offset + 4)[0]
        changed = struct.unpack_from("<I", wrapped, offset + 4)[0]
        assert (word ^ changed) & 0xFFFFF == 0
        struct.pack_into("<I", wrapped, offset + 4, word)
        struct.pack_into("<f", literals, constant - 0xFBE40, expected)
    assert wrapped == body
    guest = HERE / "guest"
    guest.mkdir(exist_ok=True)
    (guest / "body.bin").write_bytes(body)
    (guest / "literals.bin").write_bytes(literals)
    for variant in ("plain", "hw"):
        executable = guest / (variant + ".elf")
        cmd = [
            "riscv64-linux-gnu-gcc",
            "-march=rv64gc",
            "-mabi=lp64d",
            "-static",
            "-no-pie",
            "-O2",
            "-Wall",
            "-Werror",
            "-I" + str(REG / "src"),
            "-I" + str(REG.parent / "riscv-dasics-printf"),
            "-DSOFTWARE_REGS=0",
            "-Wl,-T,layout.ld",
            "-Wl,--build-id=none",
            "gate.S",
            "replay.c",
            "-o",
            str(executable),
        ]
        if variant == "plain":
            cmd.append("-DPLAIN")
        subprocess.run(cmd, check=True)
        out = Image(executable)
        symbols = {name: out.symbol(label)[0] for name, label in MARK.items()}
        first = symbols["body"]
        assert out.get(first, size) == body
        assert out.get(first + 0xFBE40 - addr, len(literals)) == literals
        assert out.symbol("__dasics_context_size")[0] == 512
        frame = out.symbol("__dasics_context_base")[0]
        assert frame % 4096 == 0
        assert len(symbols) == len(set(symbols.values()))
        if variant == "plain":
            ref = HERE / "reference"
            plain = HERE / "plain"
            plain.mkdir(exist_ok=True)
            if not (plain / "capture.bin").exists():
                (plain / "capture.bin").symlink_to(ref / "capture.bin")
            subprocess.run(["qemu-riscv64", executable], check=True, cwd=plain)
            assert (plain / "after.bin").read_bytes() == (
                ref / "after.bin"
            ).read_bytes()
            print("PASS plain replay matches QEMU reference")
        else:
            assert [
                struct.unpack("<I", out.get(out.symbol(label)[0], 4))[0]
                for label in (
                    "gate_proreg_g",
                    "gate_proreg_f",
                    "gate_clr_g",
                    "gate_clr_f",
                    "gate_leave",
                )
            ] == [0xFFF0300B, 0xFFF0400B, 0x07F0200B, 0x07F0600B, 0x500B]
            manifest = {
                "workload": "gromacs",
                "mode": "immediate",
                "guest_policy": "architectural default 0/0",
                "executable": str(executable),
                "argv0": str(executable),
                "argv": [],
                "guest_cwd": str(guest),
                "markers": symbols,
                "body_range": [first, first + size],
                "frame": frame,
                "calls": 1,
                "input_files": {"capture.bin": str(ref / "capture.bin")},
                "output_references": {"after.bin": str(ref / "after.bin")},
            }
            print(
                "PASS kernel body, constant offsets, frame and gate encodings"
            )
            (HERE / "manifest.json").write_text(
                json.dumps(manifest, indent=2) + "\n"
            )


if __name__ == "__main__":
    main()
