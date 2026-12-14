# SPDX-License-Identifier: BSD-3-Clause
"""Check the QEMU references, relocated body, gate layout and run manifest."""

import argparse
import json
import os
import re
import struct
from pathlib import Path

from elftools.elf.elffile import ELFFile
from slots import slots

HERE = Path(__file__).resolve().parent


def inspect(path, requested):
    with path.open("rb") as fp:
        elf = ELFFile(fp)
        table = elf.get_section_by_name(".symtab")

        def read(address, n):
            (offset,) = elf.address_offsets(address, n)
            fp.seek(offset)
            return fp.read(n)

        symbols = {}
        for name in requested:
            (symbol,) = table.get_symbol_by_name(name)
            symbols[name] = symbol["st_value"]
        (fn,) = table.get_symbol_by_name("avisc_")
        code = read(fn["st_value"], fn["st_size"])
        if "gate_start" in symbols:
            for label, word in (
                ("gate_proreg_g", 0xFFF0300B),
                ("gate_proreg_f", 0xFFF0400B),
                ("gate_clr_g", 0x07F0200B),
                ("gate_clr_f", 0x07F0600B),
                ("gate_leave", 0x0000500B),
            ):
                if path.name == "hw.elf":
                    (sym,) = table.get_symbol_by_name(label)
                    assert read(sym["st_value"], 4) == struct.pack("<I", word)
            assert read(symbols["z_const"], 8) == struct.pack("<d", 0.5)
            got = slots(path)
            encoded = read(symbols["private_got"], 24)
            assert encoded == struct.pack("<QQQ", *got)
            for addr, name in zip(got, ("rootr_", "gridcomr_", "fieldr_")):
                assert read(addr, 8) == struct.pack("<Q", symbols[name])
        return symbols, code


def normalized(text):
    # Four GOT loads and one constant load. Keep opcode, funct3 and both
    # register indices intact, masking only link-address immediates.
    data = bytearray(text)
    for offset in (2, 0x72, 0x9E, 0xF4, 0x174):
        hi, lo = struct.unpack_from("<II", data, offset)
        assert hi & 0x7F == 0x17 and lo & 0x7F in (0x3, 0x7)
        struct.pack_into("<II", data, offset, hi & 0xFFF, lo & 0xFFFFF)
    return data


def verify():
    os.chdir(HERE)
    case = Path(os.environ["V5_SPEC_ROOT"]) / "riscv-zeusmp"
    guest = HERE / "guest"
    ref = HERE / "reference4"
    names = """avisc_ gate_start gate_end gate_call gate_return gate_ret
        rootr_ fieldr_ gridcomr_ private_got z_const z_stack z_top
        __dasics_context_size __dasics_context_base __dasics_untrusted_start
        __dasics_untrusted_end __dasics_trusted_start __dasics_trusted_end""".split()
    s, code = inspect(guest / "hw.elf", names)
    plain, check = inspect(guest / "plain.elf", names)
    assert plain == s and check == code
    native = inspect(case / "build/zeusmp.elf", [])[1]
    caps, original = inspect(guest / "capture4.elf", ["fieldr_", "scratch_"])
    assert len(code) == 1216
    assert normalized(code) == normalized(native) == normalized(original)
    assert s["__dasics_context_size"] == 512
    frame = s["__dasics_context_base"]
    assert frame % 4096 == 0 and s["z_top"] <= frame
    assert s["z_stack"] + 16384 == s["z_top"]
    assert (
        s["avisc_"]
        == s["__dasics_untrusted_start"]
        == s["__dasics_trusted_end"]
    )
    assert s["avisc_"] + len(code) == s["__dasics_untrusted_end"]
    assert (
        s["__dasics_trusted_start"]
        <= s["gate_start"]
        < s["gate_end"]
        < s["avisc_"]
    )
    assert (ref / "zmp_inp").read_bytes() == (
        case / "data/test/input/zmp_inp"
    ).read_bytes()
    probes = (HERE / "pilot_probe/stderr").read_text()
    assert re.findall(r"changed_energy=(\d+)", probes) == [
        "0",
        "0",
        "0",
        "696",
    ]
    actual = [
        int(m, 16)
        for m in re.findall(r"base=(0x\w+)", (ref / "stderr").read_text())
    ]
    size = 133**3 * 8
    d, scratch = caps["fieldr_"], caps["scratch_"] + 21 * 133 * 8
    expected = [d, d + size]
    expected += [scratch + i * size for i in (3, 4, 5)]
    expected += [d + i * size for i in (2, 3, 4)]
    expected += [scratch + i * size for i in (0, 1, 2)]
    assert actual == expected
    input_path = ref / "avisc-input.bin"
    output_path = ref / "avisc-output.bin"
    data, output = input_path.read_bytes(), output_path.read_bytes()
    assert output == (HERE / "plain/check/avisc-output.bin").read_bytes()
    assert struct.unpack_from("<6id", data) == (3, 66, 4, 65, 25, 45, 0)
    assert struct.unpack_from("<d", output)[0] < 0
    stride = 397603 * 8
    header = 32 + 392 + 69184
    assert len(data) == header + 11 * stride
    assert len(output) == 8 + 7 * stride
    diffs = []
    for j, i in enumerate([1, 5, 6, 7, 8, 9, 10]):
        start = header + i * stride
        in_words = memoryview(data)[start : start + stride].cast("Q")
        start = 8 + j * stride
        out_words = memoryview(output)[start : start + stride].cast("Q")
        diffs.append(sum(x != y for x, y in zip(in_words, out_words)))
    assert diffs == [696] + [1224] * 6
    print("Original test call 4: energy and velocities/momenta changed", diffs)
    print(
        "All 22,265,776 output bytes matched; hardware and plain bodies identical."
    )
    markers = {
        key: s[label]
        for key, label in (
            ("start", "gate_start"),
            ("end", "gate_end"),
            ("body", "avisc_"),
            ("jump", "gate_call"),
            ("return_gate", "gate_return"),
            ("ret", "gate_ret"),
        )
    }
    binary = str(guest / "hw.elf")
    return dict(
        workload="zeusmp",
        mode="immediate",
        guest_policy="architectural default 0/0",
        executable=binary,
        argv0=binary,
        argv=[],
        guest_cwd=str(guest),
        markers=markers,
        body_range=[s["avisc_"], s["avisc_"] + len(code)],
        frame=frame,
        calls=1,
        input_files={input_path.name: str(input_path)},
        output_references={output_path.name: str(output_path)},
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions")
    parser = argparse.ArgumentParser()
    parser.add_argument("--emit", action="store_true")
    args = parser.parse_args()
    manifest = verify()
    if args.emit:
        with (HERE / "manifest.json").open("x") as fp:
            json.dump(manifest, fp, indent=2)
            fp.write("\n")
    else:
        assert json.loads((HERE / "manifest.json").read_text()) == manifest
    print("Manifest OK")
