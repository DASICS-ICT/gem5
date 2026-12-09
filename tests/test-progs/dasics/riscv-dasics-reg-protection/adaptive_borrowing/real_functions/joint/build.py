# SPDX-License-Identifier: BSD-3-Clause
"""Link both protected libraries into the same static Foreman encoder."""

import argparse
import os
import runpy
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
FUNCTIONS = HERE.parent
SUITE = FUNCTIONS.parent.parent
DASICS = SUITE.parent


def run(args, cwd=None):
    subprocess.run(args, cwd=cwd, check=True)


def gate_flags(name, policy, software=False):
    # The standalone templates export the same names. Give each gate its
    # own tracing points and data/stack bounds in the joint executable.
    aliases = {
        "h264_gate": "gate",
        "gate_call": "dasicscall",
        "gate_return": "return_gate",
        "gate_ret": "gate_ret",
        "gate_leave": "leave",
        "__dasics_context_size": "context_size",
    }
    for suffix in ("proreg_g", "proreg_f", "clr_g", "clr_f"):
        aliases["gate_" + suffix] = suffix
    for region in ("ro", "data", "stack", "result"):
        for suffix in ("", "_end"):
            aliases["h_" + region + suffix] = region + suffix
    for label in (
        "roi_save_start",
        "roi_save_end",
        "roi_restore_start",
        "roi_restore_end",
    ):
        aliases[label] = label
    aliases["h_ranges"] = "ranges"
    return [
        "-DDASICS_JOINT_CHECKS",
        f"-DSOFTWARE_REGS={int(software)}",
        f"-DJOINT_CFG={name}_regloan_cfg",
        f"-DJOINT_POLICY={policy:#x}",
        f"-DJOINT_TEXT_LO=__{name}_text_lo",
        f"-DJOINT_TEXT_HI=__{name}_text_hi",
        *(f"-D{old}={name}_{new}" for old, new in aliases.items()),
        "-I" + str(HERE),
        "-I" + str(DASICS / "riscv-dasics-printf"),
        "-I" + str(SUITE / "src"),
    ]


def prepare_bodies(batch, app):
    setup = batch / "objects" / "setup"
    setup.mkdir(parents=True, exist_ok=True)
    # The setup extractor writes the licensed fragments alongside its script.
    extractor = setup / "prepare_body.py"
    shutil.copyfile(FUNCTIONS / "setup/prepare_body.py", extractor)
    helper = runpy.run_path(str(extractor))
    cc = helper["CC"]
    flags = helper["FLAGS"]
    helper["main"]()
    setup_objects = [
        setup / name
        for name in (setup / "guest/inputs.txt").read_text().splitlines()
    ]

    chroma = batch / "objects" / "chroma"
    (chroma / "guest").mkdir(parents=True, exist_ok=True)
    run(
        [sys.executable, FUNCTIONS / "chroma/generate.py", SUITE, app, *flags],
        cwd=chroma,
    )
    macroblock = chroma / "macroblock.o"
    run([cc, *flags, "-c", chroma / "guest/macroblock.S", "-o", macroblock])
    body = chroma / "body.o"
    run([cc, *flags, "-c", chroma / "guest/body.S", "-o", body])
    chroma_body = chroma / "chroma-body.o"
    run(
        [
            "riscv64-linux-gnu-objcopy",
            "--rename-section",
            ".h264.ro=.chroma.ro",
            "--rename-section",
            ".h264.body=.chroma.body",
            body,
            chroma_body,
        ]
    )

    # The wrapped translation units redirect the original encoder's calls.
    replacements = {
        "macroblock.o": macroblock,
        "mv-search.o": setup / "guest/mv-wrapped.o",
    }
    return cc, flags, replacements, [*setup_objects, chroma_body]


def program_objects(app, replacements):
    originals = sorted((app / "build/objects/src").glob("*.o"))
    if not replacements.keys() <= {p.name for p in originals}:
        raise ValueError(f"Build the ordinary h264ref objects in {app}")
    return [replacements.get(p.name, p) for p in originals]


def prepare(batch, app):
    cc, flags, replacements, libraries = prepare_bodies(batch, app)
    objects = program_objects(app, replacements)
    for name, code in (("setup", 0x0F00700B), ("chroma", 0x0FF0700B)):
        gate = batch / "objects" / f"{name}-gate.o"
        run(
            [
                cc,
                *flags,
                *gate_flags(name, code),
                "-c",
                FUNCTIONS / name / "gate.S",
                "-o",
                gate,
            ]
        )
        objects.append(gate)
    collector = batch / "objects/checks.o"
    run([cc, *flags, "-c", HERE / "checks.c", "-o", collector])
    return cc, flags, [*objects, collector, *libraries]


def link(mode, batch, app, cc, flags, objects):
    views = []
    defs = {"ref": ["-DGOLD"], "plain": ["-DPLAIN"], "hw": []}[mode]
    for name in ("setup", "chroma"):
        view = batch / "objects" / f"{name}-view-{mode}.o"
        run(
            [
                cc,
                *flags,
                *defs,
                "-DDASICS_JOINT_CHECKS",
                f"-Dh_ranges={name}_ranges",
                f"-Dh264_gate={name}_gate",
                "-I" + str(HERE),
                "-I" + str(app / "src"),
                "-c",
                FUNCTIONS / name / "view.c",
                "-o",
                view,
            ]
        )
        views.append(view)
    run(
        [
            cc,
            *flags,
            "-Wl,-T," + str(HERE / "layout.ld"),
            "-o",
            batch / "guest" / f"{mode}.elf",
            *objects,
            *views,
            "-lm",
        ]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    batch = parser.parse_args().batch.resolve()
    (batch / "guest").mkdir(parents=True, exist_ok=True)
    app = Path(os.environ["V5_SPEC_ROOT"]).resolve() / "riscv-h264ref"
    cc, flags, objects = prepare(batch, app)
    with ThreadPoolExecutor(3) as pool:
        jobs = [
            pool.submit(link, mode, batch, app, cc, flags, objects)
            for mode in ("ref", "plain", "hw")
        ]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    main()
