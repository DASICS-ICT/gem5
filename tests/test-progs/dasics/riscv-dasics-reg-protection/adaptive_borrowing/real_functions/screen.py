# SPDX-License-Identifier: BSD-3-Clause
"""Recompute the selection evidence from the existing unprotected application traces."""

import argparse
import csv
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "native",
    type=Path,
    help="native/ directory from the real SPEC pressure screen",
)
parser.add_argument("out", type=Path, help="CSV destination")
args = parser.parse_args()
previous = args.native
targets = [
    ("h264ref-01", "SetupFastFullPelSearch"),
    ("h264ref-01", "OneComponentChromaPrediction4x4"),
    ("bzip2-02", "fallbackSort"),
]
with args.out.open("w", newline="") as output:
    writer = csv.writer(output)
    writer.writerow(
        [
            "workload",
            "function",
            "observed_pcs",
            "distinct_retired_after_denial",
            "distinct_int_alu_retired_after_denial",
            "min_after_grant_for_observed_pcs",
            "min_after_grant_for_observed_alu_pcs",
        ]
    )
    for case, name in targets:
        with (previous / case / "pressure-pcs.csv").open() as trace:
            rows = [
                r
                for r in csv.DictReader(trace)
                if r["symbol"] == name and r["bank"] == "0"
            ]
        alu = [r for r in rows if r["op"] == "1"]

        def minimum(entries):
            return min(
                (
                    int(r["min_free_after"])
                    for r in entries
                    if r["min_free_after"]
                ),
                default=None,
            )

        writer.writerow(
            [
                case,
                name,
                len(rows),
                sum(int(r["retired_rejected"]) for r in rows),
                sum(int(r["retired_rejected"]) for r in alu),
                minimum(rows),
                minimum(alu),
            ]
        )
