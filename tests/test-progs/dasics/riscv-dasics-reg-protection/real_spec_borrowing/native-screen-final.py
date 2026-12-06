# SPDX-License-Identifier: BSD-3-Clause
"""Validate counters and symbolize PC samples from bounded native runs."""

import csv
import json
import re
import subprocess
import sys
from pathlib import Path

home = Path(__file__).resolve().parent
subprocess.run(
    [sys.executable, "-B", str(home / "native-screen-report.py")],
    check=True,
    stdout=subprocess.DEVNULL,
)
bank_names = (
    "integer",
    "floating",
    "vector",
    "vector-element",
    "vector-predicate",
    "matrix",
    "condition",
)


def read(path):
    return json.loads(path.read_text())


table = []
annotations = []
for d in sorted((home / "native").iterdir()):
    info = read(d / "observation.json")
    with (d / "pressure-pcs.csv").open() as stream:
        pc = list(csv.DictReader(stream))
    # The three ordinary binaries have scalar instructions with at most one
    # simultaneously failing bank, so hardware events match the global counter.
    total_all = sum(int(x["rejects"]) for x in pc)
    if total_all != info["stats_full_registers"]:
        raise ValueError(
            f"{d}: expected {info['stats_full_registers']} sampled {total_all}"
        )
    if info["cfg"] != [96, 128, 160, 1]:
        raise ValueError(str(info["cfg"]))
    best = {}
    for r in pc:
        if not int(r["retired_rejected"]):
            continue
        key = (r["symbol"], bank_names[int(r["bank"])])
        agg = best.setdefault(
            key, {"retired": 0, "alu": 0, "example": r["pc"]}
        )
        agg["retired"] += int(r["retired_rejected"])
        if r["op"] == "1":
            agg["alu"] += int(r["retired_rejected"])
    for (f, b), v in sorted(best.items(), key=lambda e: -e[1]["retired"]):
        annotations.append(dict(case=d.name, function=f, bank=b, **v))
    table.append(
        dict(
            case=d.name,
            stop=info["stop_cause"],
            end_tick=info["end_tick"],
            reject_events=total_all,
            rejected_distinct=sum(int(r["distinct_rejected"]) for r in pc),
            retired_reject=sum(int(r["retired_rejected"]) for r in pc),
            retired_int_alu_reject=sum(
                int(r["retired_rejected"])
                for r in pc
                if r["bank"] == "0" and r["op"] == "1"
            ),
            min_correct_int_free_after=min(
                int(r["min_free_after"])
                for r in pc
                if r["bank"] == "0" and r["min_free_after"] != ""
            ),
        )
    )
for name, rows in (
    ("ordinary-screen-summary.csv", table),
    ("ordinary-functions.csv", annotations),
):
    with (home / name).open("w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=list(rows[0]))
        wr.writeheader()
        wr.writerows(rows)
print(table, annotations)
