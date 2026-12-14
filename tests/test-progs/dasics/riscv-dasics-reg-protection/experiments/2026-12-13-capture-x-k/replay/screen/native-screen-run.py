# SPDX-License-Identifier: BSD-3-Clause
"""Replay a bounded prefix of an ordinary SPEC invocation on stock v5_full."""

import configparser
import csv
import json
import os
import re
import subprocess
import sys
from pathlib import Path

batch = Path(__file__).resolve().parent
repo = next(
    p for p in batch.parents if (p / "configs/spec/spec_platform.py").exists()
)
sys.path.insert(0, str(repo / "tests/test-progs/spec"))
import run as spec


def run(name, seq, max_ticks):
    ordinary = Path(os.environ["V5_SPEC_ROOT"]) / ("riscv-" + name)
    direct = batch / "native" / f"{name}-{seq}"
    direct.mkdir(parents=True, exist_ok=False)
    obj = json.loads((ordinary / "workload.json").read_text())["sizes"]["test"]
    invocation = obj["runs"][int(seq) - 1]
    work = direct / "work"
    spec.prepare_workdir(ordinary, "test", work, None)
    sim = (
        batch.parents[1]
        / "20261206-real-function-prf-01/screen-source/build/RISCV_DASICS/gem5.opt"
    )
    m5 = direct / "m5out"
    elf = ordinary / "build" / (name + ".elf")
    cfg = repo / "configs/spec/riscv_se_v5_full.py"
    cmd = [
        "timeout",
        "--signal=INT",
        "--kill-after=30s",
        os.environ.get("NATIVE_SCREEN_TIMEOUT", "3600s"),
        str(sim),
        "--listener-mode=off",
        f"--outdir={m5}",
        str(cfg),
        "--max-ticks",
        str(max_ticks),
        "--workdir",
        str(work),
        "--stdout",
        str(work / invocation["stdout"]),
        "--stderr",
        str(work / invocation["stderr"]),
    ]
    if invocation.get("stdin"):
        cmd += ["--stdin", str(work / invocation["stdin"])]
    cmd += [str(elf), *invocation["argv"]]
    os.environ["NATIVE_SCREEN_FILE"] = str(direct / "pressure.csv")
    out = dict(
        name=name,
        seq=seq,
        elf=str(elf),
        input=invocation,
        monitor_limit=max_ticks,
        command=cmd,
    )
    (direct / "command.json").write_text(json.dumps(out, indent=2) + "\n")
    with (direct / "gem5.log").open("w") as log:
        rc = subprocess.run(
            cmd, cwd=work, stdout=log, stderr=subprocess.STDOUT
        ).returncode
    text = (direct / "gem5.log").read_text()
    m = re.search(
        r"Exiting @ tick (\d+) because (.*?)\. Guest exit code: (\d+)", text
    )
    if not m:
        raise ValueError(f"{name}/{seq} missing stop marker, host rc={rc}")
    tick, cause, code = m.groups()
    if not (
        (int(tick) == max_ticks and "limit" in cause and rc == 1)
        or (cause == "exiting with last active thread context" and rc == 0)
    ):
        raise ValueError(f"unexpected {name}/{seq} end: {m[0]}, host rc={rc}")
    conf = configparser.ConfigParser(interpolation=None)
    conf.read(m5 / "config.ini")
    c = conf["system.cpu"]
    actual = [
        c.getint(k)
        for k in (
            "numROBEntries",
            "numPhysIntRegs",
            "numPhysFloatRegs",
            "numThreads",
        )
    ]
    if actual != [96, 128, 160, 1]:
        raise ValueError(str(actual))
    bank = {}
    if not (direct / "pressure.csv").exists():
        (direct / "pressure.csv").write_text(
            "tick,event,sn,pc,bank,dest,need,free,op,opcode\n"
        )
    with (direct / "pressure.csv").open() as stream:
        for e in csv.DictReader(stream):
            bank[e["event"], e["bank"]] = (
                bank.get((e["event"], e["bank"]), 0) + 1
            )
    whole = (m5 / "stats.txt").read_text()
    rejects = int(
        (
            re.findall(
                r"^system.cpu.rename.fullRegistersEvents\s+(\d+)", whole, re.M
            )
            or ["0"]
        )[-1]
    )
    result = dict(
        end_tick=int(tick),
        stop_cause=cause,
        stats_full_registers=rejects,
        events_by_bank={":".join(k): v for k, v in bank.items()},
        cfg=actual,
    )
    (direct / "observation.json").write_text(
        json.dumps(result, indent=2) + "\n"
    )
    print(result)


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2], int(sys.argv[3]))
