# SPDX-License-Identifier: BSD-3-Clause
"""Compare four Foreman motion searches against QEMU or run a gate policy."""

import argparse
import os
import struct
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASE = Path(os.environ["V5_SPEC_ROOT"]) / "riscv-h264ref"
SPEC = Path(os.environ["GEM5_REPO_DIR"]) / "tests/test-progs/spec"
sys.path.insert(0, str(SPEC))
from run import prepare_workdir

GUEST_ARGS = ["-d", "foreman_test_encoder_baseline.cfg"]


def qemu(variant):
    case = HERE / variant
    work = case / "work"
    prepare_workdir(CASE, "test", work, None)
    with (case / "qemu.log").open("w") as log:
        subprocess.run(
            ["qemu-riscv64", HERE / "guest" / f"{variant}.elf", *GUEST_ARGS],
            cwd=work,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
        )
    return (work / "setup-check.bin").read_bytes()


def verify_reference():
    with ThreadPoolExecutor(2) as pool:
        gold, relocated = pool.map(qemu, ("ref", "plain"))
    if gold != relocated or not gold:
        raise ValueError("Official and relocated search results differ")

    offset = 0
    for call in range(4):
        meta = struct.unpack_from("<8i", gold, offset)
        if meta[:4] != (call, 0, 0, 1089) or meta[6] != 1:
            raise ValueError(f"Unexpected Foreman call {call + 1}: {meta}")
        print("call", call + 1, "mb,list,ref,npos,cx,cy,done,fast", meta)
        offset += 32 + meta[3] * 41 * 4
    if len(gold) != offset:
        raise ValueError("Unexpected number of output bytes")


def run_policy(policy):
    reference = HERE / "ref/work/setup-check.bin"
    if not reference.is_file():
        raise FileNotFoundError("Run the QEMU reference first")
    work = HERE / f"work-{policy}"
    prepare_workdir(CASE, "test", work, None)
    variant = "sw" if policy == "sw" else "hw"
    subprocess.run(
        [
            sys.executable,
            HERE.parent / "common/run.py",
            "--policy",
            policy,
            "--case",
            HERE / policy,
            "--work",
            work,
            "--elf",
            HERE / "guest" / f"{variant}.elf",
            "--start",
            "setup_start",
            "--end",
            "setup_end",
            "--body",
            "b_SetupFastFullPelSearch",
            "--calls",
            "4",
            "--mark",
            "gate_call=gate_call",
            "--mark",
            "gate_return=gate_return",
            "--mark",
            "gate_ret=gate_ret",
            "--check-file",
            f"setup-check.bin={reference}",
            "--",
            *GUEST_ARGS,
        ],
        check=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "policy", choices=("reference", "sw", "off", "0", "1", "adaptive")
    )
    policy = parser.parse_args().policy
    if policy == "reference":
        verify_reference()
    else:
        run_policy(policy)
