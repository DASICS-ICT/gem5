# SPDX-License-Identifier: BSD-3-Clause
import concurrent.futures
import configparser
import os
import subprocess
import sys

from mainsort import (
    COMMON,
    DATA,
    FILES,
    HERE,
    MODEL,
    OLD,
    REPO,
    SPEC,
    eq,
    now,
    read,
    require,
    save,
    write_csv,
)

sys.path.insert(0, str(COMMON))
from check import inspect


def experiment(dataset):
    filename, size, subset = DATA[dataset]
    out = HERE / dataset / "historical-path-sw"

    work = out / "work"
    base = HERE / dataset / "sw"
    guestwork = base / "work"
    guestelf = OLD / "build/sw.elf"
    require(
        eq(guestelf, HERE / "guest/sw.elf"), "Software ELF content differs"
    )
    expected = HERE / dataset / "qemu/after"
    m = HERE / "guest/sw.markers.json"
    info = read(m)
    cmd = [
        str(MODEL),
        "--listener-mode=off",
        f'--outdir={out/"m5out"}',
        str(HERE / "historical-config.py"),
        "--workdir",
        str(guestwork),
        "--stdout",
        str(work / "stdout"),
        "--stderr",
        str(work / "stderr"),
        str(guestelf),
        filename,
        size,
    ]
    cached = (out / "diagnostic.json").is_file()
    if cached:
        require(
            read(out / "command.json") == cmd,
            "Different previous path control",
        )
        cached_result = read(out / "diagnostic.json")
        start = cached_result["start"]
        require(
            (out / "guest.exit").read_text().strip() == "0",
            "Previous control failed",
        )
    else:
        work.mkdir(exist_ok=True, parents=True)
        path = work / filename
        if not path.exists():
            path.symlink_to(SPEC / "data" / subset / "input" / filename)
        for item in FILES:
            (work / item).touch()
        save(out / "command.json", cmd)
        env = os.environ | dict(
            GEM5_REPO_DIR=str(REPO),
            EXTRA_MODE="sw",
            DASICS_BUDGET="-1",
            EXTRA_GUEST_SYMBOLS=str(m),
            DASICS_BUDGET_EVENTS=str(out / "budget-events.csv"),
            HISTORICAL_GUEST_WORK=str(guestwork),
            HISTORICAL_HOST_WORK=str(work),
            LC_ALL="C",
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
        )
        with (out / "gem5.log").open("w") as f:
            start = now()
            print(start, "START old-argv0 SW", dataset, flush=True)
            ret = subprocess.run(
                cmd, cwd=work, env=env, stdout=f, stderr=subprocess.STDOUT
            )
        (out / "guest.exit").write_text(str(ret.returncode) + "\n")
        ret.check_returncode()
    require(
        all(eq(work / i, expected / i) for i in FILES),
        "Historical argv0 control output mismatch",
    )
    require(not (work / "stderr").stat().st_size, "Unexpected guest stderr")
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(out / "m5out/config.ini")
    require(
        cfg["system.cpu.workload"]["cwd"] == str(guestwork)
        and cfg["system.cpu.workload"]["executable"] == str(guestelf)
        and cfg["system.cpu.workload"]["cmd"].split()[0] == str(guestelf),
        "Incorrect control argv0/cwd",
    )
    baseline = read(
        (OLD if dataset == "program" else OLD / "dryer") / "comparison.json"
    )["cycles"]
    record = inspect(out, "sw", info, info["b_lo"], info["b_hi"])
    current = read(base / "validated.json")
    r = dict(
        dataset=dataset,
        start=start,
        finish=cached_result["finish"] if cached else now(),
        old_elf=str(guestelf),
        guest_cwd=str(guestwork),
        host_outputs=str(work),
        gate_cycles=record["window_cycles"],
        gate_to_exit_cycles=record["gate_to_exit_cycles"],
        history_gate=baseline["gate_cycles"]["sw"],
        history_exit=baseline["gate_to_guest_exit_cycles"]["sw"],
        new_gate=current["gate_cycles"],
        new_exit=current["gate_to_exit_cycles"],
    )
    require(
        r["gate_cycles"] == r["history_gate"]
        and r["gate_to_exit_cycles"] == r["history_exit"],
        "Old guest path did not reproduce historical software baseline",
    )
    if not cached:
        save(out / "diagnostic.json", r)
    print("PASS historical software path", dataset, flush=True)
    return r


with concurrent.futures.ThreadPoolExecutor(2) as pool:
    result = list(pool.map(experiment, DATA))
write_csv(HERE / "historical-sw-path-check.csv", result)
