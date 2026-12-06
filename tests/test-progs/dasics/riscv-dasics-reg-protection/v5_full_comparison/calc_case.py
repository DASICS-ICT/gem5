# SPDX-License-Identifier: BSD-3-Clause
"""Replay the selected beampic LEN_TRIM window and verify each dynamic call."""

import configparser
import csv
import gzip
import json
import os
import subprocess
import sys
from pathlib import Path

batch = Path(__file__).resolve().parent
repo = next(p for p in batch.parents if (p / "SConstruct").is_file())
case = repo / "tests/test-progs/spec/riscv-calculix"
ordinary = (
    Path(os.environ.get("V5_SPEC_ROOT", case.parent)).resolve() / case.name
)
root = batch / "spec-a"
gate = case / "protected/len-trim"
sys.path.insert(0, str(gate))
from run_pair import (
    inspect_pair,
    run_one,
    spec,
)

# The layout and archived profiler each import their own check.py.
sys.modules.pop("check", None)
import compare as analysis

label = sys.argv[1]
mode = "sw" if label.endswith("sw") else "hw"
case_dir = root / "calculix" / label
case_dir.mkdir(parents=True, exist_ok=True)
elfdir = root / "elfs/calculix"
elf = elfdir / f"calculix-{mode}.elf"
plan = json.loads((case / "workload.json").read_text())["sizes"]["test"]
pcs = inspect_pair(
    elfdir / "calculix-sw.elf",
    elfdir / "calculix-hw.elf",
    ordinary / "build/calculix.elf",
)
nm = subprocess.check_output(["riscv64-linux-gnu-nm", str(elf)], text=True)
assert any(
    l.split() == ["0000000000000200", "A", "__dasics_context_size"]
    for l in nm.splitlines()
)
cfg = (
    batch / "borrow_config.py"
    if label == "new-on"
    else repo / "configs/spec/riscv_se_dasics_v5_full.py"
)
exe = (
    batch / "old-gem5.opt"
    if label.startswith("old-")
    else repo / "build/RISCV_DASICS/gem5.opt"
)
if not cfg.is_file() or not exe.is_file():
    raise ValueError(f"Missing simulator/configuration: {exe} {cfg}")
original = spec.execute


def adapted(command, workdir, invocation, engine):
    command[command.index(str(repo / "build/RISCV_DASICS/gem5.opt"))] = str(
        exe
    )
    command[
        command.index(str(repo / "configs/spec/riscv_se_dasics_v5_full.py"))
    ] = str(cfg)
    return original(command, workdir, invocation, engine)


spec.execute = adapted
# Check the real test input and the first calls within a bounded simulated interval.
short = case_dir / "short"
short.mkdir()
work = short / "work"
m5 = short / "m5out"
spec.prepare_workdir(ordinary, "test", work, None)
(invocation,) = plan["runs"]
command = [
    str(exe),
    "--listener-mode=off",
    f"--outdir={m5}",
    "--debug-flags=PcCountTracker",
    "--debug-file=retire.log",
    str(cfg),
    "--workdir",
    str(work),
    "--stdout",
    str(work / invocation["stdout"]),
    "--stderr",
    str(work / invocation["stderr"]),
    "--max-ticks",
    "1400000000",
]
ordered = [
    "call_site",
    *(analysis.HW_ORDER if mode == "hw" else analysis.BASE_ORDER),
    "resume",
]
for name in ordered:
    command.extend(["--retired-pc", f"{name}={pcs[name]:#x}"])
command.extend([str(elf), *invocation["argv"]])
rc = original(["timeout", "180s", *command], work, invocation, "gem5")
if (
    rc != 1
    or "simulate() limit reached" not in (work / "gem5.log").read_text()
):
    raise ValueError(
        "LEN_TRIM smoke did not reach its bounded simulated interval"
    )
first = []
for line in (m5 / "retire.log").read_text().splitlines():
    if "retired pc=" in line:
        first.append(int(line.split("retired pc=")[1].split()[0], 16))
    if len(first) == 4 * len(ordered):
        break
if first != [pcs[n] for n in ordered] * 4:
    raise ValueError(
        "First four complete caller-to-resume sequences differ from expected path"
    )
run_one(
    mode,
    elf,
    case_dir,
    ordinary,
    plan,
    pcs,
    analysis.HOT_CALLS,
    analysis.OTHER_CALLS,
)
targets, period, rows, stats = analysis.load_run(case_dir, mode)
out = case_dir / mode / "m5out"
ini = configparser.ConfigParser(interpolation=None)
ini.read(out / "config.ini")
cpu = ini["system.cpu"]
assert (
    cpu.getint("numROBEntries"),
    cpu.getint("numPhysIntRegs"),
    cpu.getint("numPhysFloatRegs"),
    period,
) == (96, 128, 160, 500)
if label.startswith("new-"):
    assert cpu.getboolean("dasicsSaveProbe") == (label == "new-on")
    if label == "new-on":
        assert cpu.getint("dasicsNumBorrowCandidates") == 31
with gzip.open(case_dir / "windows.csv.gz", "wt", newline="") as stream:
    writer = csv.writer(stream)
    writer.writerow(
        [
            "call_pc",
            "occurrence",
            "category",
            "start_tick",
            "end_tick",
            "cycles",
        ]
    )
    for pc, n, start, end, cycles in rows:
        writer.writerow([hex(pc), n, "getnewline_", start, end, cycles])
result = dict(
    label=label,
    elf=str(elf),
    calls=len(rows),
    window_cycles=sum(r[4] for r in rows),
    whole_cycles=stats[analysis.CYCLES],
    instructions=stats["system.cpu.commitStats0.numInsts"],
    loads=stats["system.cpu.commitStats0.numLoadInsts"],
    stores=stats["system.cpu.commitStats0.numStoreInsts"],
    first_tick=rows[0][2],
    last_tick=rows[-1][3],
    config=str(out / "config.ini"),
    m5out=str(out),
    comparisons=json.loads((case_dir / mode / "result.json").read_text())[
        "comparisons"
    ],
)
spec.write_result(case_dir / "case-summary.json", result)
print(result, flush=True)
