# SPDX-License-Identifier: BSD-3-Clause
"""Exercise regloan.cfg permissions, rollback and G/F borrowing on O3."""

import argparse
import gzip
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = next(p for p in HERE.parents if (p / "src/cpu/o3/rename.cc").is_file())
PC = r"\((0x[0-9a-f]+)=>"
SN = r"\[sn:(\d+)\]"
PROCESS = re.compile("Processing instruction " + SN + " with PC " + PC)
RETIRE = re.compile(SN + " Committing instruction with PC " + PC)
FAULT = re.compile(
    "Inst " + r"\[tid:0\] " + SN + " PC " + PC + ".* has a fault"
)
ACCESS = re.compile(
    SN + r" (?:regloan\.cfg|leave) rename access: (allowed|denied)"
)
CHANGE = re.compile(SN + r" regloan policy (set|undo) old=(-?\d+) new=(-?\d+)")
SQUASH = re.compile(r"\[squash sn:(\d+)\] Squashing instructions\.")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_state(elf, trace):
    names = subprocess.check_output(
        ["riscv64-linux-gnu-nm", "-n", elf], text=True
    )
    symbols = {
        words[2]: int(words[0], 16)
        for words in map(str.split, names.splitlines())
        if len(words) == 3
    }
    pcs, retired, faults, access, writes, undo = {}, {}, {}, {}, {}, {}
    current = -1
    boundary = None
    seen_text = set()
    with gzip.open(trace, "rt") as stream:
        for line in stream:
            for text in ("regloan.cfg 0, auto", "regloan.cfg off, 1"):
                if text in line:
                    seen_text.add(text)
            if "[tid:0]" not in line:
                continue
            if m := PROCESS.search(line):
                pcs[int(m[1])] = int(m[2], 16)
            elif m := RETIRE.search(line):
                retired[int(m[1])] = int(m[2], 16)
            elif m := FAULT.search(line):
                faults[int(m[1])] = int(m[2], 16)
            elif m := ACCESS.search(line):
                access[int(m[1])] = m[2]
            elif m := SQUASH.search(line):
                boundary = int(m[1])
            elif m := CHANGE.search(line):
                sn, op, old, new = int(m[1]), m[2], int(m[3]), int(m[4])
                require(
                    current == old, ("discontinuous policy", sn, current, old)
                )
                current = new
                if op == "set":
                    require(sn not in writes, ("duplicate write", sn))
                    writes[sn] = old, new
                else:
                    require(
                        sn not in undo
                        and boundary is not None
                        and sn > boundary
                        and writes.get(sn) == (new, old),
                        ("invalid undo", sn, boundary),
                    )
                    undo[sn] = boundary

    require(
        current == -1 and len(seen_text) == 2, "final state or disassembly"
    )
    require(not undo.keys() & retired.keys(), "wrong-path instruction retired")
    require(
        all(access.get(sn) == "allowed" for sn in writes), "unauthorized write"
    )
    expected = {
        "initial_zero": (-1, 0),
        "initial_base": (0, 0xE0),
        "cfg_exit": (0xE0, 0),
        "leave_exit": (0xE0, 0x1F),
        "after_leave_zero": (-1, 0),
        "after_denial_cfg": (0, 0xE0),
    }
    for label, transition in expected.items():
        at_pc = [sn for sn, pc in retired.items() if pc == symbols[label]]
        require(len(at_pc) == 1 and writes.get(at_pc[0]) == transition, label)
    for loop, new in (("cfg", 0x1F), ("leave", -1)):
        require(
            any(
                pcs[sn] == symbols[f"{loop}_wrong"]
                and writes[sn] == (0xE0, new)
                and retired.get(branch) == symbols[f"{loop}_branch"]
                for sn, branch in undo.items()
            ),
            f"missing wrong-path {loop} rollback",
        )
    for label in (
        "bad_imm",
        "bad_rs1",
        "bad_rd",
        "denied_cfg",
        "disabled_cfg",
    ):
        denied = [sn for sn, pc in faults.items() if pc == symbols[label]]
        require(len(denied) == 1, label)
        sn = denied[0]
        expected_access = None if label.startswith("bad_") else "denied"
        require(
            access.get(sn) == expected_access
            and sn not in writes
            and sn not in retired,
            label,
        )


def state_case(directory, gem5, mode, privilege):
    output = directory / mode
    output.mkdir()
    elf = output / "state.elf"
    subprocess.run(
        [
            "riscv64-linux-gnu-gcc",
            "-march=rv64imac_zicsr",
            "-mabi=lp64",
            "-nostdlib",
            "-nostartfiles",
            "-static",
            "-no-pie",
            "-Wl,--build-id=none",
            "-Wl,-Ttext=0x80000000",
            "-Wl,-e,_start",
            f"-DBOOT_PRIV={privilege}",
            str(HERE / "state.S"),
            "-o",
            elf,
        ],
        check=True,
    )
    log = output / "gem5.log"
    with log.open("w") as stream:
        subprocess.run(
            [
                gem5,
                "--listener-mode=off",
                f"--outdir={output}",
                "--debug-flags=Rename,Commit,Exec",
                "--debug-file=state.trace.gz",
                REPO / "configs/dasics/riscv_dasics_o3_v5_full.py",
                elf,
            ],
            cwd=output,
            stdout=stream,
            stderr=subprocess.STDOUT,
            timeout=90,
            check=True,
        )
    require("semi:ADP_Stopped_ApplicationExit" in log.read_text(), mode)
    check_state(elf, output / "state.trace.gz")
    print(
        f"PASS {mode}: trusted decode, precise denials and wrong-path rollback"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new result directory")
    parser.add_argument(
        "--gem5", type=Path, default=REPO / "build/RISCV_DASICS/gem5.opt"
    )
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True)
    gem5 = args.gem5.resolve()
    with ThreadPoolExecutor(3) as pool:
        jobs = [
            pool.submit(state_case, output, gem5, mode, priv)
            for mode, priv in (("U", 0), ("S", 1))
        ]
        jobs.append(
            pool.submit(
                subprocess.run,
                [
                    sys.executable,
                    "-B",
                    HERE / "pools.py",
                    output / "pools",
                    gem5,
                ],
                check=True,
            )
        )
        for job in jobs:
            job.result()
