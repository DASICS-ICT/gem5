# SPDX-License-Identifier: BSD-3-Clause
"""Check production-anchor call windows before the full policy sweep."""

import csv
import json
import sys
from pathlib import Path

from audit import audit

b = Path(__file__).resolve().parent
a = b.parents[2] / "experiments/2026-12-13-scalar-capture/five"
previous = list(csv.DictReader((a / "calls.csv").open()))
summary = list(csv.DictReader((a / "measurements.csv").open()))
for w in sys.argv[1:] or sorted({x["workload"] for x in summary}):
    for mode, old in [("OFF", "off"), ("C0U", "all"), ("R0U", None)]:
        root = b / "primary" / mode / w
        result = json.loads((root / "verified.json").read_text())
        stats = audit(root)
        assert result["retired_save"] == stats["retire"]
        assert result["retired_load"] == stats["load"]
        assert result["retired_borrower"] == stats["owner_commit"]
        if old is not None:
            matches = [v for v in previous if v["workload"] == w]
            (row,) = (
                v
                for v in summary
                if v["workload"] == w and v["version"] == old
            )
            assert result["full_cycles"] == int(row["roi"]), (
                mode,
                w,
                result["full_cycles"],
                row["roi"],
            )
            assert result["window_cycles"] == int(row["gate"])
            current = list(csv.DictReader((root / "windows.csv").open()))
            assert len(current) == len(matches)
            for x, y in zip(matches, current):
                assert (
                    x["call"] == y["call"]
                    and x[old + "_gate"] == y["window_cycles"]
                )
                assert int(x[old + "_start"]) * 500 == int(y["start_tick"])
                assert int(x[old + "_stop"]) * 500 == int(y["end_tick"])
        print(
            "PASS",
            w,
            mode,
            "cycles",
            result["full_cycles"],
            "G/F charges",
            stats["G_charge"],
            stats["F_charge"],
        )
