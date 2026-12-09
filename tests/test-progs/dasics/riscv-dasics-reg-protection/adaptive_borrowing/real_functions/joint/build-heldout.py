#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Build address-aligned software and hardware gates for the held-out frame."""

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import heldout_slice
from elftools.elf.elffile import ELFFile

import build

POLICIES = {
    "sw": (None, None),
    "off": (None, None),
    "immediate": (0, 0),
    "auto": (14, 14),
    "per-function": (0, 15),
}
GATES = ("setup", "chroma")
MARKERS = (
    "gate",
    "roi_save_start",
    "proreg_g",
    "proreg_f",
    "clr_g",
    "clr_f",
    "dasicscall",
    "return_gate",
    "leave",
    "gate_ret",
    "stack",
    "stack_end",
    "data",
    "data_end",
    "ro",
    "ro_end",
    "ranges",
)


def configure_word(integer_policy):
    # A zero placeholder lies behind the gate's existing taken entry jump.
    if integer_policy is None:
        return 0
    return (0xF0 | integer_policy) << 20 | 0x700B


def gate(mode, cc, flags, batch):
    objects = []
    for name, policy in zip(GATES, POLICIES.get(mode, POLICIES["off"])):
        obj = batch / "objects" / f"{name}-gate-{mode}.o"
        build.run(
            [
                cc,
                *flags,
                *build.gate_flags(name, configure_word(policy), mode == "sw"),
                "-DDASICS_HELDOUT",
                "-c",
                build.FUNCTIONS / name / "gate.S",
                "-o",
                obj,
            ]
        )
        objects.append(obj)
    return objects


def views(cc, flags, batch, app, mode, definitions):
    compiled = []
    for name in GATES:
        obj = batch / "objects" / f"{name}-view-{mode}.o"
        build.run(
            [
                cc,
                *flags,
                *definitions,
                "-DDASICS_HELDOUT",
                f"-Dh_ranges={name}_ranges",
                f"-Dh264_gate={name}_gate",
                "-I" + str(app / "src"),
                "-c",
                build.FUNCTIONS / name / "view.c",
                "-o",
                obj,
            ]
        )
        compiled.append(obj)
    return compiled


def jal_target(word, pc):
    if word & 0xFFF != 0x06F:
        raise ValueError(f"Expected j at {pc:#x}")
    delta = (
        (word >> 31) << 20
        | (word >> 12 & 0xFF) << 12
        | (word >> 20 & 1) << 11
        | (word >> 21 & 0x3FF) << 1
    )
    return pc + (delta ^ 0x100000) - 0x100000


def layout(batch):
    data = {}
    compare = None
    hw_sections = None
    for mode, strategies in POLICIES.items():
        with (batch / "guest" / f"{mode}.elf").open("rb") as stream:
            elf = ELFFile(stream)
            symbols = elf.get_section_by_name(".symtab")

            def addr(label):
                st = symbols.get_symbol_by_name(label)
                if not st or len({v["st_value"] for v in st}) != 1:
                    raise ValueError(f"{mode}: missing or ambiguous {label}")
                return st[0]["st_value"]

            def word(pc):
                (offset,) = elf.address_offsets(pc, 4)
                stream.seek(offset)
                return int.from_bytes(stream.read(4), "little")

            points = {
                label: addr(label)
                for label in (
                    "heldout_mb_boundary",
                    "b_SetupFastFullPelSearch",
                    "b_chroma",
                    "__dasics_context_base",
                    "chroma_result",
                    "chroma_result_end",
                )
            }
            for name in GATES:
                points.update(
                    {
                        f"{name}_{marker}": addr(f"{name}_{marker}")
                        for marker in MARKERS
                    }
                )
            layout = [
                (s.name, s["sh_addr"], s["sh_size"])
                for s in elf.iter_sections()
                if s["sh_flags"] & 2
            ]
            if compare is None:
                compare = points, layout
            elif (points, layout) != compare:
                raise ValueError(
                    f"{mode}: timed symbols or loadable section layouts differ"
                )

            cfg_pcs = []
            for name, policy in zip(GATES, strategies):
                jump = points[f"{name}_roi_save_start"]
                cfg = addr(f"{name}_regloan_cfg")
                cfg_pcs.append(cfg)
                if word(cfg) != configure_word(policy) or jal_target(
                    word(jump), jump
                ) != cfg + (4 if policy is None else 0):
                    raise ValueError(
                        f"{mode}/{name}: wrong configuration word or control path"
                    )

            if mode != "sw":
                contents = []
                for sec in elf.iter_sections():
                    if (
                        not sec["sh_flags"] & 2
                        or sec["sh_type"] == "SHT_NOBITS"
                    ):
                        continue
                    raw = bytearray(sec.data())
                    for cfg in cfg_pcs:
                        loc = cfg - sec["sh_addr"]
                        if 0 <= loc < len(raw):
                            raw[loc : loc + 4] = bytes(4)
                    # Off also skips the configuration slot with the common entry jump.
                    for g in GATES:
                        loc = points[f"{g}_roi_save_start"] - sec["sh_addr"]
                        if 0 <= loc < len(raw):
                            raw[loc : loc + 4] = bytes(4)
                    contents.append(bytes(raw))
                if hw_sections is None:
                    hw_sections = contents
                elif contents != hw_sections:
                    raise ValueError(
                        f"{mode}: hardware ELF differs outside the policy words and entry jumps"
                    )
            data[mode] = dict(
                markers=points, config_pcs=cfg_pcs, policies=strategies
            )
    (batch / "layout.json").write_text(json.dumps(data, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    batch = parser.parse_args().batch.resolve()
    (batch / "guest").mkdir(parents=True, exist_ok=True)
    app = Path(os.environ["V5_SPEC_ROOT"]).resolve() / "riscv-h264ref"
    cc, flags, original_replacements, libraries = build.prepare_bodies(
        batch, app
    )
    roi = batch / "objects" / "roi"
    heldout_slice.build(app / "src", roi)
    replacements = dict(
        original_replacements, **{"slice.o": roi / "heldout-slice.o"}
    )
    program = build.program_objects(app, replacements)
    view = {
        k: views(cc, flags, batch, app, k, defs)
        for k, defs in (
            ("ref", ["-DGOLD"]),
            ("plain", ["-DPLAIN"]),
            ("protected", []),
        )
    }

    def link(mode):
        gate_objects = gate(mode, cc, flags, batch)
        build.run(
            [
                cc,
                *flags,
                "-Wl,--build-id=none",
                "-Wl,-T," + str(build.HERE / "layout.ld"),
                "-o",
                batch / "guest" / f"{mode}.elf",
                *program,
                *gate_objects,
                roi / "heldout-boundary.o",
                *libraries,
                *view.get(mode, view["protected"]),
                "-lm",
            ]
        )

    with ThreadPoolExecutor(max_workers=7) as pool:
        list(pool.map(link, ("ref", "plain", *POLICIES)))
    layout(batch)


if __name__ == "__main__":
    main()
