# SPDX-License-Identifier: BSD-3-Clause
"""Recover guest-visible strings, retirement markers and reference files."""

import csv
import json
import subprocess
from pathlib import Path

BUDGET = "20261209-h264-loan-budget-01"
EXTRA = "20261209-extra-functions-loan-budget-01"
BYOUDOIN = "20261210-bzip2-byoudoin-budget-01"
REAL = "20261206-real-function-prf-01"
FUNCTIONS = "20261207-real-functions-delay-sweep-01"
DELAY = "20261206-mainsort-borrow-delay-sweep-01"
ADAPTIVE = "20261207-mainsort-adaptive-01"
H264 = "20261207-h264-adaptive-01"
MORE = "20261207-more-real-borrowers-01"
SORT = ("program", "dryer")
VIDEO = [
    "foreman_qcif.yuv",
    "foreman_test_encoder_baseline.cfg",
    "leakybucketrate.cfg",
]
PROFILE = (
    "numThreads",
    "numROBEntries",
    "numPhysIntRegs",
    "numPhysFloatRegs",
    "dasicsNumBorrowCandidates",
)


def read(path):
    return json.loads(path.read_text())


def rows(path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream)


def require(test, message):
    if not test:
        raise ValueError(message)


def host_path(runs, name):
    # Rewrite host lookups only. Guest argv and cwd retain the archive prefix.
    parts = Path(name).parts
    (i,) = (
        i
        for i in range(len(parts) - 2)
        if parts[i : i + 2] == ("build", "runs")
    )
    suffix = parts[i + 2 :]
    require(".." not in suffix, name)
    return runs.joinpath(*suffix)


def directory(group, w, p):
    if group == "budget":
        if w == "joint":
            return Path(BUDGET, p)
        if w == "byoudoin":
            return Path(BYOUDOIN, p)
        if w == "dist":
            return Path(EXTRA, "dist/cases", p)
        return Path(EXTRA, "mainsort", w, p)
    if group == "delay":
        if w in SORT and p == "sw":
            return Path(
                REAL,
                "bzip-main-sort",
                "dryer" if w == "dryer" else "",
                "runs/sw",
            )
        return Path(DELAY if w in SORT else FUNCTIONS, w, p)
    if w in ("setup", "chroma", "fallback"):
        return Path(MORE, w, "runs" if w == "fallback" else "", p)
    return Path(ADAPTIVE if w in SORT else H264, w, p)


def cpu_process(path):
    system = read(path)["system"]
    cpu = system["cpu"]
    if isinstance(cpu, list):
        (cpu,) = cpu
    require(
        system["clk_domain"]["clock"] == [500]
        and [cpu[k] for k in PROFILE] == [1, 96, 128, 160, 31],
        path,
    )
    return cpu, cpu["workload"][0]


def case_spec(runs, group, w, p):
    d = runs / directory(group, w, p)
    variant = "sw" if p == "sw" else "hw"
    run = d / variant if w == "strtok" else d
    _, proc = cpu_process(run / "m5out/config.json")
    argv = proc["cmd"]
    elf = host_path(runs, proc["executable"])
    work = host_path(runs, proc["output"]).parent
    start, end = "start", "end"
    if w == "joint":
        markers = read(d / "markers.json")
        start = end = "heldout_mb_boundary"
    elif group == "budget":
        f = (
            Path("dist/guest", variant + "-markers.json")
            if w == "dist"
            else Path("mainsort/guest", variant + ".markers.json")
        )
        markers = read(runs / EXTRA / f)["markers"]
    elif group == "delay" and w in SORT and p == "sw":
        start, end = "sort_gate", "gate_ret"
        symbols = subprocess.check_output(
            ["riscv64-linux-gnu-nm", "-n", elf], text=True
        )
        markers = {
            x[-1]: int(x[0], 16)
            for line in symbols.splitlines()
            if (x := line.split()) and x[-1] in (start, end)
        }
    else:
        cmd = (
            read(run / "result.json")["command"]
            if w == "strtok"
            else read(d / "command.json")
        )
        markers = dict(
            cmd[i + 1].split("=")
            for i, v in enumerate(cmd)
            if v == "--retired-pc"
        )
        if w in SORT:
            start, end = "sort_gate", "gate_ret"
        elif w.startswith("huff-"):
            start, end = "huff_gate", "gate_ret"
        elif w == "strtok":
            start, end = "call_", "resume_"
    keep = {
        start,
        end,
        "proreg_g",
        "setup_proreg_g",
        "chroma_proreg_g",
        "setup_gate",
        "chroma_gate",
    }
    markers = {
        k: int(str(v), 0)
        for k, v in markers.items()
        if k in keep or (w == "strtok" and k.startswith(("call_", "resume_")))
    }
    for label in (start, end):
        require(any(k.startswith(label) for k in markers), (d, label))

    oracle, inputs = work, VIDEO
    if w == "joint":
        oracle, outputs = runs / BUDGET / "reference/work", [
            "heldout-output.bin",
            "heldout-meta.txt",
        ]
    elif w in ("dist", "dct"):
        oracle = (
            runs / EXTRA / "dist/reference/work"
            if group == "budget"
            else runs / REAL / f"h264-{w}/ref/work"
        )
        outputs = [f"protected-{w}-checks.csv"]
    elif w in ("setup", "chroma"):
        oracle = runs / MORE / w / "ref/work"
        outputs = ["setup-check.bin" if w == "setup" else "chroma-outputs.bin"]
    elif w in (*SORT, "byoudoin"):
        oracle = (
            runs / BYOUDOIN / "qemu/after"
            if w == "byoudoin"
            else runs / EXTRA / "mainsort" / w / "qemu/after"
        )
        inputs, outputs = [argv[1]], [
            "ptr.bin",
            "budget.bin",
            "ftab.bin",
            "quadrant.bin",
            "block.bin",
        ]
    elif w == "fallback":
        oracle = runs / MORE / "fallback/capture/after"
        inputs = [
            "dryer.jpg",
            "ref-eclass.bin",
            "ref-fmap.bin",
            "ref-bhtab.bin",
        ]
        outputs = ["fmap.bin", "eclass.bin", "bhtab.bin"]
    elif w == "strtok":
        inputs, outputs = ["test.mps"], ["test.out", "test.stderr"]
        checks = read(run / "result.json")["comparisons"]
        require(checks and all(c["status"] == "PASS" for c in checks), run)
    else:
        require(
            w.startswith("huff-") and host_path(runs, argv[1]).is_file(),
            (d, argv),
        )
        inputs, outputs = [], ["stdout"]
        require(
            (oracle / "stdout").read_text().strip()
            == "validated 256 real BZ2_hbMakeCodeLengths calls",
            oracle,
        )
    require(all(Path(n).name == n for n in inputs + outputs), d)
    for f in [
        elf,
        *(work / n for n in inputs),
        *(oracle / n for n in outputs),
    ]:
        require(f.is_file(), f)
    return dict(
        group=group,
        workload=w,
        policy=p,
        start=start,
        end=end,
        markers=markers,
        cwd=proc["cwd"],
        argv=argv,
        env=proc["env"],
        elf=str(elf),
        stdout=Path(proc["output"]).name,
        stderr=Path(proc["errout"]).name,
        archivework=str(work),
        inputs=inputs,
        outputs=outputs,
        oracle=str(oracle),
        limit={"k0": 0, "k1": 1, "k2": 2, "k4": 4}.get(p, -1),
        legacy=(
            -1
            if group == "budget" or p in ("off", "sw")
            else 14 if p == "adaptive" else int(p)
        ),
    )
