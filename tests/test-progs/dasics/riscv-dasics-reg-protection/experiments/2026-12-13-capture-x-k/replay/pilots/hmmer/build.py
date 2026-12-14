# SPDX-License-Identifier: BSD-3-Clause
"""Build and validate an isolated first-16-call SPEC HMMER workload."""

import json
import os
import re
import shutil
import struct
import subprocess as sp
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REG = next(d for d in HERE.parents if d.name == "riscv-dasics-reg-protection")
ROOT = REG.parents[3]
SPEC = Path(
    os.environ.get(
        "V5_SPEC_ROOT", ROOT.parent / "gem5-dasics/tests/test-progs/spec"
    )
)
CASE = SPEC / "riscv-hmmer"
FLAGS = [
    "-O2",
    "-DSPEC_CPU",
    "-DNDEBUG",
    "-D_FILE_OFFSET_BITS=64",
    "-DSPEC_CPU_LP64",
    "-static",
    "-march=rv64gc",
    "-mabi=lp64d",
    "-I" + str(CASE / "src"),
    "-I" + str(REG / "src"),
    "-I" + str(REG.parent / "riscv-dasics-printf"),
]
CC = "riscv64-linux-gnu-gcc"
COMMAND = json.loads((CASE / "workload.json").read_text())
ARGV = COMMAND["sizes"]["test"]["runs"][0]["argv"]
INPUT = CASE / "data/test/input/bombesin.hmm"


def compile_body(unit, name, path):
    asm = sp.check_output(
        [CC, *FLAGS, "-S", CASE / f"src/{unit}.c", "-o", "-"], text=True
    )
    segment = re.search(
        rf"(?ms)^{name}:.*?^\s*\.size\s+{name},[^\n]*", asm
    ).group()
    output = "b_" + name
    section = "body" if name == "P7Viterbi" else "helpers"
    segment = re.sub(rf"\b{name}\b", output, segment)
    for callee in ("ResizePlan7Matrix", "Scorify"):
        segment = segment.replace(f"{callee}@plt", "b_" + callee)
    # This guest supplies a pre-sized workspace and a null traceback argument.
    for callee in ("sre_realloc", "P7ViterbiTrace", "__stack_chk_fail"):
        segment = segment.replace(f"{callee}@plt", "b_invalid_call")
    assert "@plt" not in segment
    extra = ""
    if name == "P7Viterbi":

        def local_guard(match):
            reg = match[1]
            return (
                f"1: auipc {reg},%pcrel_hi(.Lguard_slot)\n"
                f"   ld {reg},%pcrel_lo(1b)({reg})"
            )

        segment, count = re.subn(
            r"(?m)^\s*la\s+(\w+),__stack_chk_guard$", local_guard, segment
        )
        assert count == 2
        extra = """
.section .hmmer.constants,"a"
.balign 8
.Lguard_slot: .quad .Lprivate_guard
.Lprivate_guard: .quad 0x197b0012
.section .hmmer.helpers,"ax"
.global b_invalid_call
b_invalid_call:
    unimp
"""
    elif name == "Scorify":
        literal = re.search(r"(?m)^\.LC4:\n\s*\.word\s+\d+", asm).group()
        extra = '\n.section .hmmer.constants,"a"\n.balign 4\n' + literal
    else:
        extra = '\n.section .hmmer.constants,"a"\n.LC0: .asciz "unsupported"'
    source = (
        f'.section .hmmer.{section},"ax"\n.balign 2\n'
        f".global {output}\n.type {output},@function\n"
        + segment
        + "\n"
        + extra
        + '\n.section .note.GNU-stack,"",@progbits\n'
    )
    obj = path / f"{name}.o"
    sp.run(
        [CC, *FLAGS, "-x", "assembler", "-c", "-o", obj, "-"],
        text=True,
        input=source,
        check=True,
    )
    return obj


def run_qemu(path, mode):
    d = path / mode
    d.mkdir()
    shutil.copyfile(INPUT, d / INPUT.name)
    command = ["qemu-riscv64", path / f"{mode}.elf", *ARGV]
    with (d / "qemu.log").open("x") as out:
        sp.run(
            command,
            cwd=d,
            check=True,
            stdout=out,
            stderr=sp.STDOUT,
            timeout=20,
        )
    result = (d / "viterbi.bin").read_bytes()
    position = 0
    lengths = []
    for _ in range(16):
        length, score = struct.unpack_from("<if", result, position)
        assert 0 < length <= 2048
        lengths.append(length)
        position += 8 + 4 * ((length + 1) * 37 + 1)
    assert position == len(result)
    print(mode, lengths, "output bytes", position)
    return result


def main():
    if len(sys.argv) != 2 or not __debug__:
        raise SystemExit("Usage: python3 -B build.py NEW_DIRECTORY")
    path = Path(sys.argv[1]).resolve()
    path.mkdir()
    extra = [
        compile_body("fast_algorithms", "P7Viterbi", path),
        compile_body("core_algorithms", "ResizePlan7Matrix", path),
        compile_body("mathsupport", "Scorify", path),
    ]
    ordinary = sorted((CASE / "build/objects/src").glob("*.o"))
    assert ordinary
    for mode, macro in (
        ("reference", "-DGOLD"),
        ("direct", "-DDIRECT"),
        ("hw", "-DSOFTWARE_REGS=0"),
    ):
        sp.run(
            [
                CC,
                *FLAGS,
                macro,
                "-Wl,--wrap=P7Viterbi",
                "-Wl,-T," + str(HERE / "layout.ld"),
                "-o",
                path / (mode + ".elf"),
                *ordinary,
                HERE / "view.c",
                HERE / "gate.S",
                *extra,
                "-lm",
            ],
            check=True,
        )
    ref = run_qemu(path, "reference")
    assert run_qemu(path, "direct") == ref
    binary = path / "hw.elf"
    symbols = {}
    for line in sp.check_output(
        ["riscv64-linux-gnu-nm", binary], text=True
    ).splitlines():
        parts = line.split()
        if len(parts) == 3:
            symbols[parts[2]] = int(parts[0], 16)
    markers = {
        k: symbols[v]
        for k, v in (
            ("start", "gate_start"),
            ("end", "gate_end"),
            ("body", "b_P7Viterbi"),
            ("jump", "gate_call"),
            ("return_gate", "gate_return"),
            ("proreg_g", "gate_proreg_g"),
            ("proreg_f", "gate_proreg_f"),
            ("clr_g", "gate_clr_g"),
            ("clr_f", "gate_clr_f"),
            ("leave", "gate_leave"),
        )
    }
    assert len(set(markers.values())) == len(markers)
    assert symbols["__dasics_context_size"] == 512
    assert symbols["__dasics_context_base"] % 4096 == 0
    assert symbols["__dasics_untrusted_start"] == markers["body"]
    assert symbols["__dasics_trusted_end"] == markers["body"]
    assert (
        symbols["__dasics_trusted_start"] <= markers["start"] < markers["body"]
    )
    assert symbols["hmmer_stack_end"] <= symbols["__dasics_context_base"]
    for func in ("P7Viterbi", "b_P7Viterbi"):
        out = sp.check_output(
            [
                "riscv64-linux-gnu-objdump",
                "-d",
                "--disassemble=" + func,
                binary,
            ],
            text=True,
        )
        (path / (func + ".asm")).write_text(out)

    def ops(func):
        return re.findall(
            r"(?m)^\s*[0-9a-f]+:\s+[0-9a-f]+\s+(\S+)",
            (path / (func + ".asm")).read_text(),
        )

    assert len(ops("P7Viterbi")) == 360
    assert ops("P7Viterbi") == ops("b_P7Viterbi")
    manifest = dict(
        workload="hmmer",
        mode="immediate",
        guest_policy="architectural default 0/0",
        executable=str(binary),
        argv0=str(binary),
        argv=ARGV,
        guest_cwd=str(HERE / "guest"),
        markers=markers,
        body_range=[markers["body"], symbols["__dasics_untrusted_end"]],
        frame=symbols["__dasics_context_base"],
        calls=16,
        input_files={INPUT.name: str(INPUT)},
        output_references={"viterbi.bin": str(path / "reference/viterbi.bin")},
    )
    (HERE / "guest").mkdir(exist_ok=True)
    with (HERE / "manifest.json").open("x") as out:
        json.dump(manifest, out, indent=2)
        out.write("\n")
    print("PASS QEMU bytes, instruction mnemonics and hardware layout")


if __name__ == "__main__":
    main()
