# SPDX-License-Identifier: BSD-3-Clause
"""Compare each matching call, retaining mean, tails, and total program cycles."""

import csv
import gzip
import json
from collections import Counter
from pathlib import Path

batch = Path(__file__).resolve().parent
variants = ("old-sw", "old-hw", "new-sw", "new-off", "new-on")
rows = []
for name in ("calculix", "soplex", "bwaves"):
    if name == "bwaves":
        work = batch / name
        table = work / "all-paired.csv.gz"
        totals = {
            v: json.loads((work / v / "cycles.json").read_text())[
                "whole_program_cycles"
            ]
            for v in variants
        }
    else:
        work = batch / "spec-a" / name
        table = work / "paired-all.csv.gz"
        totals = {
            v: json.loads((work / v / "case-summary.json").read_text())[
                "whole_cycles"
            ]
            for v in variants
        }
    count = 0
    changes = Counter()
    sw_moves = hw_moves = borrow_moves = 0
    with gzip.open(table, "rt") as stream:
        for entry in csv.DictReader(stream):
            old_sw, old_hw, new_sw, new_off, new_on = (
                int(entry[v]) for v in variants
            )
            sw_moves += new_sw != old_sw
            hw_moves += new_on != old_hw
            borrow_moves += new_on != new_off
            changes[(new_sw - new_on) - (old_sw - old_hw)] += 1
            count += 1
    expected = {"calculix": 93148, "soplex": 9596, "bwaves": 139392}[name]
    assert count == expected
    rows.append(
        dict(
            workload=name,
            count=count,
            changed_savings=count - changes[0],
            changed_sw=sw_moves,
            changed_hw=hw_moves,
            changed_on_off=borrow_moves,
            min_change=min(changes),
            max_change=max(changes),
            total_change=sum(delta * n for delta, n in changes.items()),
            **{
                k.replace("-", "_") + "_program_cycles": v
                for k, v in totals.items()
            },
        )
    )
with (batch / "spec-window-comparison.csv").open("w", newline="") as dest:
    out = csv.DictWriter(dest, fieldnames=list(rows[0]))
    out.writeheader()
    out.writerows(rows)
