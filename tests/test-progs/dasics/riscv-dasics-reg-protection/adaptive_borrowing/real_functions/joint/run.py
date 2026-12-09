# SPDX-License-Identifier: BSD-3-Clause
"""Run the official Foreman test through an ordinary or protected joint guest."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from elftools.elf.elffile import ELFFile

HERE = Path(__file__).resolve().parent
REPO = Path(os.environ["GEM5_REPO_DIR"]).resolve()
sys.path.insert(0, str(REPO / "tests/test-progs/spec"))
from run import prepare_workdir  # tests/test-progs/spec/run.py


def markers(elf_path):
    tracked = ["b_SetupFastFullPelSearch", "b_chroma"]
    for name in ("setup", "chroma"):
        tracked.extend(
            f"{name}_{event}"
            for event in (
                "regloan_cfg",
                "proreg_g",
                "proreg_f",
                "clr_g",
                "clr_f",
                "dasicscall",
                "return_gate",
                "leave",
                "gate_ret",
            )
        )
        tracked.extend(f"__{name}_text_{bound}" for bound in ("lo", "hi"))
    values = {}
    with elf_path.open("rb") as stream:
        table = ELFFile(stream).get_section_by_name(".symtab")
        for name in tracked:
            addresses = {
                int(e["st_value"])
                for e in table.get_symbol_by_name(name) or []
                if e["st_shndx"] != "SHN_UNDEF"
            }
            if len(addresses) != 1:
                raise ValueError(
                    f"Expected one definition of {name}: {addresses}"
                )
            values[name] = addresses.pop()
    return values


def run(batch, mode):
    app = (
        Path(
            os.environ.get("V5_SPEC_ROOT", REPO / "tests/test-progs/spec")
        ).resolve()
        / "riscv-h264ref"
    )
    invocations = json.loads((app / "workload.json").read_text())["sizes"][
        "test"
    ]["runs"]
    if len(invocations) != 1 or invocations[0]["argv"] != [
        "-d",
        "foreman_test_encoder_baseline.cfg",
    ]:
        raise ValueError("Expected the official Foreman test invocation")
    hw = mode == "gem5"
    case = (
        batch
        / {"gem5": "hardware", "qemu": "reference", "plain": "plain"}[mode]
    )
    work = case / "work"
    elf = (
        batch
        / "guest"
        / {"gem5": "hw.elf", "qemu": "ref.elf", "plain": "plain.elf"}[mode]
    )
    if not elf.is_file():
        raise FileNotFoundError(elf)
    prepare_workdir(app, "test", work, None)
    if hw:
        sim = REPO / "build/RISCV_DASICS/gem5.opt"
        (batch / "markers.json").write_text(
            json.dumps(markers(elf), indent=2) + "\n"
        )
        cmd = [
            str(sim),
            "--listener-mode=off",
            f"--outdir={case/'m5out'}",
            "--debug-activate=system.cpu.rename",
            "--debug-file=rename.log.gz",
            str(HERE / "config.py"),
            "--workdir",
            str(work),
            "--stdout",
            str(work / "stdout"),
            "--stderr",
            str(work / "stderr"),
        ]
    else:
        cmd = ["qemu-riscv64"]
    cmd.extend([str(elf), *invocations[0]["argv"]])
    (case / "command.json").write_text(json.dumps(cmd, indent=2) + "\n")
    env = os.environ | {
        "LC_ALL": "C",
        "JOINT_BATCH": str(batch),
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
    }
    with (case / (mode + ".log")).open("w") as out:
        result = subprocess.run(
            cmd, cwd=work, env=env, stdout=out, stderr=subprocess.STDOUT
        )
    (case / "exit-code").write_text(f"{result.returncode}\n")
    result.check_returncode()
    for name in ("joint-results.bin", "joint-counts.txt"):
        if not (work / name).stat().st_size:
            raise ValueError(f"{case}: empty {name}")
    print(mode, (work / "joint-counts.txt").read_text().strip(), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("mode", choices=["qemu", "plain", "gem5"])
    args = parser.parse_args()
    run(args.batch.resolve(), args.mode)
