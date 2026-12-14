# SPDX-License-Identifier: BSD-3-Clause
"""Bracket each gate with extra time to include speculative dispatch."""

import csv
from pathlib import Path

root = Path(__file__).resolve().parent
old = root.parent / "20261213-capture-x-k-01"
for mode in ("C12", "C13"):
    path = old / "primary" / mode / "chroma/windows.csv"
    data = list(csv.DictReader(path.open()))
    assert len(data) == 256
    last = 0
    with (root / "plans" / (mode + ".txt")).open("x") as f:
        for r in data:
            first, end = (
                int(r["start_tick"]) - 48 * 500,
                int(r["end_tick"]) + 48 * 500,
            )
            assert last < first
            print(r["call"], first, end, file=f)
            last = end
