# SPDX-License-Identifier: BSD-3-Clause
"""Validate after-allocation histograms and observer neutrality."""

import csv
import json
import sys
from collections import Counter
from pathlib import Path

import run

root = Path(__file__).resolve().parent
out = []
for work in sys.argv[2:]:
    d = root / "C0U" / work
    baseline = root.parent / "primary/C0U" / work
    m = json.loads((d / "manifest.json").read_text())
    a = run.verify(d, m, resume=True)
    b = json.loads((baseline / "verified.json").read_text())
    for key in (
        "first_gate_tick",
        "exit_tick",
        "full_cycles",
        "window_cycles",
        "retired_save",
        "retired_load",
        "retired_borrower",
    ):
        assert a[key] == b[key], (work, key)
    for f in ("windows.csv", "xk.csv", "m5out/committed.csv"):
        assert (d / f).read_bytes() == (baseline / f).read_bytes(), (f, work)
    counts = list(csv.DictReader((d / "m5out/histogram.csv").open()))
    records = list(csv.DictReader((d / "m5out/margins.csv").open()))
    assert [v["set"] for v in records] == ["renamed", "retired"]
    assert int(records[0]["ops"]) >= int(records[1]["ops"]) > 0
    for r in records:
        for bank in ("G", "F"):
            hist = {
                int(i["remaining"]): int(i["n"])
                for i in counts
                if i["bank"] == bank and i["set"] == r["set"]
            }
            assert sum(hist.values()) == int(r["ops"])
            assert min(hist) == int(r[bank.lower() + "_free_min"])
            r[bank.lower() + "_at_most_12"] = sum(
                v for n, v in hist.items() if n <= 12
            )
        out.append(dict(workload=work, calls=a["calls"], **r))
        print(work, r["set"], r["ops"], r["g_free_min"], r["f_free_min"])
with (root / sys.argv[1]).open("x") as f:
    w = csv.DictWriter(f, fieldnames=out[0], lineterminator="\n")
    w.writeheader()
    w.writerows(out)
