# SPDX-License-Identifier: BSD-3-Clause
"""Link the real Foreman caller against the software and hardware gates."""

import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import prepare_body

HERE = Path(__file__).resolve().parent
REG = Path(os.environ["GEM5_REPO_DIR"]) / "tests/test-progs/dasics"
CASE = Path(os.environ["V5_SPEC_ROOT"]) / "riscv-h264ref"


def build(policy, objects, private_objects):
    gcc = prepare_body.CC
    flags = prepare_body.FLAGS
    gate = f"guest/gate-{policy}.o"
    view = f"guest/view-{policy}.o"
    view_flags = {"ref": ["-DGOLD"], "plain": ["-DPLAIN"]}.get(policy, [])
    subprocess.run(
        [
            gcc,
            *flags,
            "-I" + str(CASE / "src"),
            *view_flags,
            "-c",
            "view.c",
            "-o",
            view,
        ],
        cwd=HERE,
        check=True,
    )
    subprocess.run(
        [
            gcc,
            *flags,
            "-I" + str(REG / "riscv-dasics-printf"),
            "-I" + str(REG / "riscv-dasics-reg-protection/src"),
            "-DSOFTWARE_REGS=" + str(int(policy == "sw")),
            "-c",
            "gate.S",
            "-o",
            gate,
        ],
        cwd=HERE,
        check=True,
    )
    subprocess.run(
        [
            gcc,
            *flags,
            "-Wl,-T,layout.ld",
            "-o",
            f"guest/{policy}.elf",
            *objects,
            "guest/mv-wrapped.o",
            view,
            gate,
            *private_objects,
            "-lm",
        ],
        cwd=HERE,
        check=True,
    )


def main():
    originals = CASE / "build/objects/src"
    if not (originals / "mv-search.o").is_file():
        raise FileNotFoundError(
            f"Build the ordinary h264ref objects in {originals}"
        )
    objects = [
        p for p in sorted(originals.glob("*.o")) if p.name != "mv-search.o"
    ]
    prepare_body.main()
    private_objects = (HERE / "guest/inputs.txt").read_text().splitlines()
    with ThreadPoolExecutor(4) as pool:
        jobs = [
            pool.submit(build, policy, objects, private_objects)
            for policy in ("ref", "plain", "sw", "hw")
        ]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    main()
