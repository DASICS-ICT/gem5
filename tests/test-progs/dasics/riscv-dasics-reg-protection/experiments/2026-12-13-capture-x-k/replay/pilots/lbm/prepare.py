# SPDX-License-Identifier: BSD-3-Clause
"""Capture one full SPEC test collision and replay its original instructions."""

import filecmp
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from elftools.elf.elffile import ELFFile

PILOT = Path(__file__).resolve().parent
ROOT = next(
    p for p in PILOT.parents if (p / "configs/spec/spec_platform.py").is_file()
)
CASE = (
    Path(
        os.environ.get(
            "V5_SPEC_ROOT", ROOT.parent / "gem5-dasics/tests/test-progs/spec"
        )
    ).resolve()
    / "riscv-lbm"
)
ORIGINAL = CASE / "build/lbm.elf"
SYMBOL = "LBM_performStreamCollide"
GRID_BYTES = 214400000
DASICS = ROOT / "tests/test-progs/dasics"
ARGS = json.loads((CASE / "workload.json").read_text())["sizes"]["test"][
    "runs"
][0]["argv"]
GCC = [
    "riscv64-linux-gnu-gcc",
    "-std=gnu11",
    "-Wall",
    "-Wextra",
    "-O2",
    "-static",
    "-fno-pie",
    "-no-pie",
    "-march=rv64gc",
    "-mabi=lp64d",
    "-Wl,--build-id=none",
    "-I" + str(CASE / "src"),
    "-I" + str(DASICS / "riscv-dasics-printf"),
    "-I" + str(DASICS / "riscv-dasics-reg-protection/src"),
]


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def run(cmd, cwd, file=None):
    print(now(), cwd, *cmd, flush=True)
    subprocess.run(cmd, cwd=cwd, timeout=120, check=True, stdout=file)


def extract(guest):
    text = subprocess.check_output(
        [
            "riscv64-linux-gnu-objdump",
            "-d",
            "--disassemble=" + SYMBOL,
            ORIGINAL,
        ],
        text=True,
    )
    lines = [
        s
        for s in text.splitlines()
        if re.match(r"\s+[0-9a-f]+:\s+[0-9a-f]+\s+", s)
    ]
    assert all(not re.search(r"\b(gp|tp|jal|jalr)\b", s) for s in lines)
    refs = []
    for i, s in enumerate(lines):
        if "\tauipc\t" in s:
            refs.append(int(lines[i + 1].split("# ")[1].split()[0], 16))
    # This guest is specific to the installed RV64 object and its literal pool.
    assert len(lines) == 385 and len(refs) == 18, (len(lines), len(refs))
    ro = min(refs)
    size = max(refs) + 8 - ro
    with ORIGINAL.open("rb") as stream:
        elf = ELFFile(stream)
        (sym,) = elf.get_section_by_name(".symtab").get_symbol_by_name(SYMBOL)
        addr, length = sym["st_value"], sym["st_size"]
        assert (addr, length, ro, size) == (0x109BC, 0x53A, 0x69740, 0x90)
        assert elf.get_section_by_name(".rodata")["sh_addr"] <= ro
        for name, va, n in (("body.bin", addr, length), ("ro.bin", ro, size)):
            (offset,) = elf.address_offsets(va, n)
            stream.seek(offset)
            (guest / name).write_bytes(stream.read(n))
    (guest / "body.S").write_text(f"""
    .section .lbm.body,"ax",@progbits
    .space {addr % 8}
    .global b_lbm
    .type b_lbm,@function
b_lbm:
    .incbin "body.bin"
    .size b_lbm,.-b_lbm
    .global lbm_ro_delta
    .equ lbm_ro_delta,{ro-addr}
    .section .lbm.ro,"a",@progbits
    .incbin "ro.bin"
    .section .note.GNU-stack,"",@progbits
""")
    return ro - addr


def check_elf(elf_path, guest, delta):
    with elf_path.open("rb") as stream:
        elf = ELFFile(stream)
        symbols = {
            s.name: s["st_value"]
            for s in elf.get_section_by_name(".symtab").iter_symbols()
        }

        def image(addr, size):
            (offset,) = elf.address_offsets(addr, size)
            stream.seek(offset)
            return stream.read(size)

        assert symbols["lbm_ro"] - symbols["b_lbm"] == delta
        for name, fn in (("b_lbm", "body.bin"), ("lbm_ro", "ro.bin")):
            blob = (guest / fn).read_bytes()
            assert image(symbols[name], len(blob)) == blob
        for name, word in (
            ("gate_proreg_g", 0xFFF0300B),
            ("gate_proreg_f", 0xFFF0400B),
            ("gate_clr_g", 0x07F0200B),
            ("gate_clr_f", 0x07F0600B),
            ("gate_leave", 0x0000500B),
        ):
            assert image(symbols[name], 4) == word.to_bytes(4, "little")
        assert symbols["__dasics_context_size"] == 512
        assert symbols["__dasics_context_base"] % 4096 == 0
        assert symbols["__dasics_untrusted_start"] <= symbols["b_lbm"]
        assert symbols["b_lbm"] + 0x53A <= symbols["__dasics_untrusted_end"]
        assert (
            symbols["__dasics_trusted_start"]
            <= elf["e_entry"]
            < symbols["__dasics_trusted_end"]
        )
        assert symbols["lbm_stack_end"] <= symbols["__dasics_context_base"]
        return symbols


def compile_guest():
    guest = PILOT / "guest"
    guest.mkdir()
    delta = extract(guest)
    run(
        [
            *GCC,
            PILOT / "replay.c",
            PILOT / "gate.S",
            "body.S",
            "-Wl,-T," + str(PILOT / "layout.ld"),
            "-o",
            "hw.elf",
        ],
        guest,
    )
    check_elf(guest / "hw.elf", guest, delta)
    print(
        "PASS exact 385-instruction body, 18 PC-relative constants, masks and frame."
    )


def capture():
    reference = PILOT / "reference"
    reference.mkdir()
    objects = CASE / "build/objects/src"
    run(
        [
            *GCC,
            PILOT / "capture.c",
            objects / "main.o",
            objects / "lbm.o",
            "-Wl,--wrap=" + SYMBOL,
            "-lm",
            "-o",
            "capture.elf",
        ],
        reference,
    )
    (reference / ARGS[-1]).symlink_to(CASE / "data/test/input" / ARGS[-1])
    with (reference / "lbm.out").open("xb") as f:
        run(["qemu-riscv64", "./capture.elf", *ARGS], reference, f)
    baseline = CASE / "build/run-qemu/test"
    result = json.loads((baseline / "result.json").read_text())
    assert (
        result["status"] == "OK"
        and result["comparisons"][0]["status"] == "PASS"
    )
    assert filecmp.cmp(
        reference / "lbm.out", baseline / "01/lbm.out", shallow=False
    )
    for name in ("source.bin", "destination.bin", "collided.bin"):
        assert (reference / name).stat().st_size == GRID_BYTES
    print("PASS original call snapshot and complete 20-step QEMU output.")


def replay():
    guest, reference = PILOT / "guest", PILOT / "reference"
    hw = guest / "hw.elf"
    symbols = check_elf(hw, guest, 0x69740 - 0x109BC)
    direct = PILOT / "direct"
    direct.mkdir()
    paths = {n: str(reference / n) for n in ("source.bin", "destination.bin")}
    for name, path in paths.items():
        (direct / name).symlink_to(path)
    run(["qemu-riscv64", hw, "qemu"], direct)
    assert filecmp.cmp(
        direct / "collided.bin", reference / "collided.bin", shallow=False
    )
    assert not filecmp.cmp(
        reference / "collided.bin",
        reference / "destination.bin",
        shallow=False,
    )
    data = dict(
        workload="lbm",
        mode="immediate",
        guest_policy="architectural default 0/0",
        executable=str(hw),
        argv0=str(hw),
        argv=[],
        guest_cwd=str(guest),
        markers=dict(
            start=symbols["start_gate"],
            end=symbols["end_gate"],
            body=symbols["b_lbm"],
            jump=symbols["gate_call"],
            return_gate=symbols["gate_return"],
            ret=symbols["gate_ret"],
        ),
        body_range=[symbols["b_lbm"], symbols["b_lbm"] + 0x53A],
        frame=symbols["__dasics_context_base"],
        calls=1,
        input_files=paths,
        output_references={"collided.bin": str(reference / "collided.bin")},
    )
    with (PILOT / "manifest.json").open("x") as output:
        json.dump(data, output, indent=2)
        output.write("\n")
    print(
        "PASS direct QEMU replay against every byte of first collision, including halo."
    )


if __name__ == "__main__":
    assert __debug__
    os.environ["TMPDIR"] = str(PILOT)
    for stage in sys.argv[1:] or ["build", "capture", "replay"]:
        {"build": compile_guest, "capture": capture, "replay": replay}[stage]()
    print(now(), "OK")
