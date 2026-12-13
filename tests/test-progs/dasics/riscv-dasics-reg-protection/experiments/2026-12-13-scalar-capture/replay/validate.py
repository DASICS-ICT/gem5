# SPDX-License-Identifier: BSD-3-Clause
"""Validate CPU and guest settings against the paired-run protocol."""

import configparser
import csv
import re
from pathlib import Path


def save_csv(p, rs):
    if not rs:
        return
    with p.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rs[0], lineterminator="\n")
        w.writeheader()
        w.writerows(rs)


def check_config(case, a):
    cfg = configparser.ConfigParser(interpolation=None)
    with (case / "m5out/config.ini").open() as f:
        cfg.read_file(f)
    core = cfg["system.cpu"]
    assert [
        core.getint(k)
        for k in (
            "numThreads",
            "numROBEntries",
            "numPhysIntRegs",
            "numPhysFloatRegs",
            "dasicsNumBorrowCandidates",
        )
    ] == [1, 96, 128, 160, 31]
    assert "dasicsIntLoanBudget" not in core and cfg[
        "system.workload"
    ].getboolean("dasics_init")
    assert core.getboolean("dasicsSaveProbe") == (
        a["mode"] not in ("sw", "off")
    )
    assert cfg[core["clk_domain"]].getint("clock") == 500
    p = cfg["system.cpu.workload"]
    assert (
        p["cmd"].split() == [a["argv0"], *a["argv"]]
        and p["cwd"] == a["guest_cwd"]
    )
    assert Path(p["executable"]).samefile(a["executable"])
    assert p["env"] == "LC_ALL=C OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1"
    assert p["output"] == str(case / "work/stdout") and p["errout"] == str(
        case / "work/stderr"
    )
    redirect = cfg[cfg["system"]["redirect_paths"]]
    assert redirect["app_path"].rstrip("/") == a["guest_cwd"] and redirect[
        "host_paths"
    ].rstrip("/") == str(case / "work")
    return cfg


def exit_tick(case):
    matches = re.findall(
        r"^Exiting @ tick (\d+) because exiting with last active thread context\. Guest exit code: 0$",
        (case / "gem5.log").read_text(),
        re.M,
    )
    assert len(matches) == 1, (case, matches)
    return int(matches[0])
