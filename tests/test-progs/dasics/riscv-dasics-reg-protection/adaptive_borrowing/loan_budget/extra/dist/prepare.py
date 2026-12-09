# SPDX-License-Identifier: BSD-3-Clause
"""Put regloan.cfg G=0,F=off into existing find_distortion gate padding."""

import json
import os
import re
import struct
import subprocess
from pathlib import Path

from elftools.elf.elffile import ELFFile


def gate_markers(path):
    disassembly = subprocess.check_output(
        [
            "riscv64-linux-gnu-objdump",
            "-d",
            "--disassemble=h264_wrapper",
            path,
        ],
        text=True,
    )
    call = re.findall(
        r"^\s*([0-9a-f]+):\s+(\w+)\s+jal\s+\w+ <h264_gate>",
        disassembly,
        re.MULTILINE,
    )
    if len(call) != 1:
        raise ValueError(f"{path}: expected one call to h264_gate")
    pc, encoding = call[0]
    start = int(pc, 16)
    return {"start": start, "end": start + len(encoding) // 2}


def symbols(elf):
    return {
        s.name: s["st_value"]
        for s in elf.get_section_by_name(".symtab").iter_symbols()
    }


def jump(delta):
    if not 0 < delta < 2048 or delta % 2:
        raise ValueError(f"Unexpected gate jump distance {delta}")
    return 0x6F | ((delta >> 1) << 21)


def patch_gate(source, target):
    data = bytearray(source.read_bytes())
    with source.open("rb") as stream:
        elf = ELFFile(stream)
        sym = symbols(elf)
        start = sym["roi_save_start"]
        proreg = sym["gate_proreg_g"]
        cfg = proreg - 4
        expected_words = (
            (start, jump(proreg - start)),
            (cfg, 0),
            (proreg, 0xFFF0300B),
        )
        for addr, expected in expected_words:
            offset = next(elf.address_offsets(addr, 4))
            if struct.unpack_from("<I", data, offset)[0] != expected:
                raise ValueError(
                    f"{source}: unexpected gate word at {addr:#x}"
                )
        # Move the jump target back one word without relocating the gate body.
        for addr, word in ((start, jump(cfg - start)), (cfg, 0x0F00700B)):
            struct.pack_into(
                "<I", data, next(elf.address_offsets(addr, 4)), word
            )
    if target.exists():
        if target.read_bytes() != data:
            raise ValueError(
                f"{target}: existing ELF differs; use a fresh batch"
            )
    else:
        tmp = target.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.chmod(0o755)
        tmp.replace(target)


def main():
    source = Path(os.environ["DASICS_REAL_BATCH"]) / "h264-dist/guest"
    guest = Path(__file__).resolve().parent / "guest"
    guest.mkdir(exist_ok=True)
    patch_gate(source / "hw.elf", guest / "hw.elf")
    for mode, path in (("sw", source / "sw.elf"), ("hw", guest / "hw.elf")):
        with path.open("rb") as stream:
            sym = symbols(ELFFile(stream))
        markers = gate_markers(path)
        for key in ("gate_call", "gate_return", "gate_ret"):
            markers[key] = sym[key]
        markers["body"] = sym["b_h264_dist"]
        if mode == "hw":
            markers.update(
                cfg=sym["gate_proreg_g"] - 4,
                proreg_g=sym["gate_proreg_g"],
                leave=sym["gate_leave"],
            )
        obj = dict(
            markers=markers,
            frame=sym["__dasics_context_base"],
            body_lo=sym["__dasics_untrusted_start"],
            body_hi=sym["__dasics_untrusted_end"],
        )
        (guest / f"{mode}-markers.json").write_text(
            json.dumps(obj, indent=2) + "\n"
        )


if __name__ == "__main__":
    main()
