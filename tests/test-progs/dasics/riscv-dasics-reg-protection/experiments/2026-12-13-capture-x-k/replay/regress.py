# SPDX-License-Identifier: BSD-3-Clause
"""Use the validated guests to exercise admission, rollback, and issue."""

import csv
import datetime
import json
import os
import subprocess
import sys
from collections import Counter
from concurrent.futures import (
    ThreadPoolExecutor,
    as_completed,
)
from pathlib import Path

B = Path(__file__).resolve().parent
sys.path.insert(0, str(B))
from audit import audit

old = B / "checks/functional"
exe = B / "model/build/RISCV_DASICS/gem5.opt"
prefix = B / "model/tests/test-progs/dasics/riscv-dasics-save-prefix"
config = prefix / "src/config.py"
jobs = []
for mode in ["R", "C"]:
    for k in ["0", "1", "2", "3", "U"]:
        for x in ["0", "1"]:
            for case in ["mix", "branch", "fault"]:
                jobs.append((mode + x + k, case))
    for case in [
        "retain-before-capture",
        "retain-squash",
        "retain-after-write",
        "sequential-calls",
        "fpr-save-forward",
        "owner-only",
        "fpr-31",
        "gpr-8",
        "dual-load-replay",
        "fpr-fma-replay",
    ]:
        jobs.append((mode + "01", case))
    for k in "0123U":
        for case in ["budget", "rollback"]:
            jobs.append((mode + "0" + k, case))
    for case in ["fault-pair4", "fault-pair18"]:
        jobs.append((mode + "03", case))


def run(job):
    mode, case = job
    out = dest / mode / case
    out.mkdir(parents=True)
    env = os.environ | {
        "XK_RELEASE": "capture" if mode[0] == "C" else "retire",
        "XK_X": mode[1],
        "XK_K": "unlimited" if mode[2] == "U" else mode[2],
        "XK_LOG": str(out / "xk.csv"),
    }
    if case in ("mix", "fault", "branch", "fault-pair4", "fault-pair18"):
        args = [
            config,
            "--float-regs",
            "48",
            old / "limits/checks/guests" / f"{case}.elf",
        ]
    elif case in ("budget", "rollback"):
        env["GEM5_REPO_DIR"] = str(B / "model")
        args = [
            B / "checks/guests/config.py",
            B / "checks/guests" / f"{case}.elf",
        ]
    elif case == "owner-only":
        args = [
            prefix / "regressions/edges/config.py",
            "--max-pending-borrows",
            "0",
            "0",
            "--case",
            "owner-only",
            old / "edges/checks/owner-fault.elf",
        ]
    else:
        args = [config]
        if case.startswith("fpr"):
            args += ["--float-regs", "48"]
        args.append(old / case / "guest.elf")
    cmd = [
        exe,
        "--listener-mode=off",
        f"--outdir={out}",
        "--debug-flags=O3RegPressure",
        "--debug-file=events.gz",
        *args,
    ]
    with (out / "run.log").open("x") as stream:
        print(
            datetime.datetime.now().isoformat(), *cmd, file=stream, flush=True
        )
        result = subprocess.run(
            cmd,
            stdout=stream,
            stderr=subprocess.STDOUT,
            cwd=B / "model",
            env=env,
            timeout=90,
        )
        print(
            datetime.datetime.now().isoformat(), result.returncode, file=stream
        )
    (out / "exit-code").write_text(str(result.returncode) + "\n")
    text = (out / "run.log").read_text()
    assert (
        result.returncode == 0
        and (
            "[OK] DASICS register protection: "
            + ("PRF pressure" if case == "budget" else "normal")
        )
        in text
        and "ADP_Stopped_ApplicationExit" in text
    ), text[-260:]
    counts = audit(out)
    if case == "mix":
        if mode[1] == "0" and mode[2] != "U":
            assert counts["G_charge"] == int(mode[2])
        assert counts["F_charge"] and counts["F_issue"]
        if mode[2] == "0":
            assert not counts["G_reserve"]
    if case == "retain-before-capture":
        assert counts["refund"] > 0 and not counts["charge"]
    if case in ("retain-squash", "retain-after-write"):
        assert counts["keep"] and not counts["refund"]
    return dict(mode=mode, case=case, **counts)


if __name__ == "__main__":
    dest = B / "checks" / sys.argv[1]
    dest.mkdir()
    data = []
    failures = []
    with ThreadPoolExecutor(26) as pool:
        trials = {pool.submit(run, j): j for j in jobs}
        for f in as_completed(trials):
            try:
                data.append(f.result())
            except Exception as e:
                import traceback

                print("FAILED", trials[f], repr(e))
                traceback.print_exc()
                failures.append(trials[f])
    if data:
        with (dest / "summary.csv").open("x") as stream:
            writer = csv.DictWriter(
                stream,
                fieldnames=list(dict.fromkeys(k for r in data for k in r)),
                lineterminator="\n",
                restval="0",
            )
            writer.writeheader()
            writer.writerows(
                sorted(data, key=lambda r: (r["case"], r["mode"]))
            )
    print("PASS", len(data), "of", len(jobs), "failed", failures)
    assert not failures
