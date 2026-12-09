# SPDX-License-Identifier: BSD-3-Clause
"""Run complete original SPEC mainSort calls under per-invocation GPR quotas."""

import argparse
import concurrent.futures
import csv
import datetime
import filecmp
import json
import os
import shutil
import struct
import subprocess
from pathlib import Path

from elftools.elf.elffile import ELFFile

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ["GEM5_REPO_DIR"]).resolve()
SUITE = REPO / "tests/test-progs/dasics/riscv-dasics-reg-protection"
MODEL = (
    Path(os.environ["DASICS_LOAN_BUDGET_BATCH"]).resolve()
    / "model/build/RISCV_DASICS/gem5.opt"
)
OLD = Path(os.environ["DASICS_REAL_BATCH"]).resolve() / "bzip-main-sort"
COMMON = HERE.parent / "common"
SPEC = Path(os.environ["V5_SPEC_ROOT"]).resolve() / "riscv-bzip2"
DATA = {
    "program": ("input.program", "5", "all"),
    "dryer": ("dryer.jpg", "2", "test"),
}
BUDGET = {"sw": -1, "k0": 0, "k1": 1, "k2": 2, "k4": 4, "unlimited": -1}
FILES = ("ptr.bin", "block.bin", "quadrant.bin", "ftab.bin", "budget.bin")


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def read(path):
    return json.loads(path.read_text())


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2) + "\n")


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def eq(p, q):
    return filecmp.cmp(p, q, shallow=False)


def rows(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def write_csv(path, records):
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(records[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(records)


def jdelta(word):
    assert word & 0xFFF == 0x6F
    j = (
        ((word >> 31) << 20)
        | (((word >> 21) & 1023) << 1)
        | (((word >> 20) & 1) << 11)
        | (((word >> 12) & 255) << 12)
    )
    return (j ^ (1 << 20)) - (1 << 20)


def jword(delta):
    assert delta % 2 == 0 and -(1 << 20) <= delta < (1 << 20)
    return (
        ((delta >> 20 & 1) << 31)
        | ((delta >> 1 & 1023) << 21)
        | ((delta >> 11 & 1) << 20)
        | ((delta >> 12 & 255) << 12)
        | 0x6F
    )


def elf_info(path):
    with path.open("rb") as f:
        elf = ELFFile(f)
        syms = elf.get_section_by_name(".symtab")

        def sym(k):
            return syms.get_symbol_by_name(k)[0]["st_value"]

        m = dict(
            start=sym("sort_gate"),
            end=sym("gate_ret"),
            body=sym("b_main_sort"),
            gate_call=sym("gate_call"),
            gate_return=sym("gate_return"),
            gate_ret=sym("gate_ret"),
            proreg_g=sym("gate_proreg_g"),
            leave=sym("gate_leave"),
        )
        return dict(
            markers=m,
            frame=sym("__dasics_context_base"),
            b_lo=sym("__dasics_untrusted_start"),
            b_hi=sym("__dasics_untrusted_end"),
            body_end=sym("b_main_sort")
            + syms.get_symbol_by_name("b_main_sort")[0]["st_size"],
            enter=sym("roi_save_start"),
            loaded_sections={
                s.name: [s["sh_addr"], s["sh_size"]]
                for s in elf.iter_sections()
                if s["sh_flags"] & 2
            },
        )


def prepare():
    # Use the measured gate's reserved padding so the real caller and body
    # retain their exact layout. Only the entrance jump and its target change.
    guest = HERE / "guest"
    guest.mkdir(exist_ok=True)
    old_hw = OLD / "build/hw.elf"
    old_sw = OLD / "build/sw.elf"
    sw = elf_info(old_sw)
    hw = elf_info(old_hw)
    require(sw == hw, "Software and hardware measured gate layouts differ")
    start = hw["enter"]
    first = hw["markers"]["proreg_g"]
    cfg = first - 4
    with old_hw.open("rb") as stream:
        e = ELFFile(stream)
        (jump_offset,) = e.address_offsets(start, 4)
        (policy_offset,) = e.address_offsets(cfg, 8)
    data = bytearray(old_hw.read_bytes())
    base = bytes(data)
    old_j = struct.unpack_from("<I", data, jump_offset)[0]
    require(
        start + jdelta(old_j) == first,
        "Jump does not address first hardware protection instruction",
    )
    require(
        struct.unpack_from("<II", data, policy_offset) == (0, 0xFFF0300B),
        "Expected four padding bytes before PROREG.G",
    )
    struct.pack_into("<I", data, jump_offset, jword(cfg - start))
    struct.pack_into("<I", data, policy_offset, 0x0F00700B)
    (guest / "hw.elf").write_bytes(data)
    (guest / "hw.elf").chmod(0o700)
    shutil.copy2(old_sw, guest / "sw.elf")
    require(
        elf_info(guest / "hw.elf") == hw and eq(guest / "sw.elf", old_sw),
        "ELF text/data/layout or SW identity",
    )
    require(
        {i for i, (x, y) in enumerate(zip(base, data)) if x != y}
        <= set(range(jump_offset, jump_offset + 4))
        | set(range(policy_offset, policy_offset + 4)),
        "Unrelated guest changes",
    )
    with (guest / "sw.elf").open("rb") as stream:
        e = ELFFile(stream)
        (off,) = e.address_offsets(start, 4)
        stream.seek(off)
        sj = int.from_bytes(stream.read(4), "little")
        require(
            start + jdelta(sj) != cfg,
            "Software accidentally targets the cfg slot",
        )
    hw["markers"]["cfg"] = cfg
    # Marker names before PROREG/LEAVE are aliases into ordinary SW code:
    # only ask for configuration/protection markers in the hardware ELF.
    for name, info in [("sw", sw), ("hw", hw)]:
        if name == "sw":
            info["markers"].pop("proreg_g")
            info["markers"].pop("leave")
        save(guest / f"{name}.markers.json", info)

    def capture(item):
        filename, size, _ = DATA[item]
        cap = HERE / item / "qemu"
        cap.parent.mkdir(exist_ok=True)
        if not (cap / "verification.json").exists():
            with (cap.parent / "capture.log").open("w") as log:
                subprocess.run(
                    [
                        "python3",
                        "-B",
                        SUITE
                        / "real_spec_borrowing/bzip-main-sort/capture_call.py",
                        SPEC,
                        item,
                        "--output",
                        cap,
                    ],
                    check=True,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
        v = read(cap / "verification.json")
        require(
            v["status"] == "PASS" and v["official_output_match"],
            "Ordinary QEMU did not match official test output",
        )
        expected = OLD / ("capture" if item == "program" else "dryer/capture")
        require(
            v["first_call"]["argv"] == [filename, size]
            and v["first_call"]["nblock"]
            == read(expected / "call.json")["nblock"],
            "Call identity mismatch",
        )
        require(
            eq(
                cap / "work" / (filename + ".out"),
                SPEC / "data/test/output" / (filename + ".out"),
            )
            and all(
                eq(cap / "after" / f, expected / "after" / f) for f in FILES
            ),
            "QEMU reference changed",
        )
        print(
            f"PASS {item}: ordinary QEMU n={v['first_call']['nblock']:,}, five output regions verified",
            flush=True,
        )

    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        list(pool.map(capture, DATA))
    save(
        HERE / "layout.json",
        dict(
            cfg_pc=hex(cfg),
            cfg_word="0x0f00700b",
            entry_jump_pc=hex(start),
            previous=hex(old_j),
            modified=hex(jword(cfg - start)),
            gate=hex(hw["markers"]["start"]),
            body=hex(hw["markers"]["body"]),
            frame=hex(hw["frame"]),
        ),
    )
    print(
        "PASS unchanged ELF sections and aligned SW/HW gate, real body, CFG, and data addresses",
        flush=True,
    )
    (HERE / "prepared").touch()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["prepare", "run", "check"])
    opts = ap.parse_args()
    if opts.action == "prepare":
        prepare()
    else:
        from measurement import (
            measure,
            report,
        )

        if opts.action == "run":
            measure()
        else:
            report()
