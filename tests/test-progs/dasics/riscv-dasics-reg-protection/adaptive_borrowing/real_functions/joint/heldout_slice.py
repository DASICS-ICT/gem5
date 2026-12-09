# SPDX-License-Identifier: BSD-3-Clause
"""Instrument the ordinary frame-coding call in a locally supplied slice TU."""

import argparse
import re
import runpy
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent


def build(source, output):
    config = runpy.run_path(str(HERE.parent / "setup/prepare_body.py"))
    cc = [config["CC"], *config["FLAGS"], "-I", str(source)]
    output.mkdir(parents=True, exist_ok=True)
    assembly = output / "heldout-slice.S"
    subprocess.run([*cc, "-S", source / "slice.c", "-o", assembly], check=True)
    code = assembly.read_text()
    # MBAFF has multiple starts and trial encodes per committed macroblock.
    # Only the ordinary path calls the encoder immediately after starting it.
    pattern = re.compile(
        r"(?m)^(\s*call\s+)start_macroblock(@plt)?"
        r"(?=\s*\n\s*call\s+encode_one_macroblock(?:@plt)?\s*\n"
        r"\s*li\s+a0,1\s*\n\s*call\s+write_one_macroblock)"
    )
    updated, count = pattern.subn(r"\g<1>heldout_mb_boundary\g<2>", code)
    if count != 1:
        raise ValueError(f"Expected one non-MBAFF start call, found {count}")
    assembly.write_text(updated)
    subprocess.run(
        [*cc, "-c", assembly, "-o", output / "heldout-slice.o"], check=True
    )
    subprocess.run(
        [
            *cc,
            "-c",
            HERE / "heldout-boundary.c",
            "-o",
            output / "heldout-boundary.o",
        ],
        check=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "source", type=Path, help="Licensed h264ref src/ directory"
    )
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    build(args.source.resolve(), args.output.resolve())
