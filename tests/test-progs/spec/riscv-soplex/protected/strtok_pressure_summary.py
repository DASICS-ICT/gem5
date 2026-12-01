# SPDX-License-Identifier: BSD-3-Clause
"""Summarize per-call register pressure and paired software/hardware cycles."""

import csv
from collections import Counter
from math import ceil
from statistics import (
    mean,
    median,
)

from perf_compare import EXPECTED
from run_pair import spec


def gains(rows):
    if not rows:
        return {"calls": 0, "mean_saved_cycles": None}
    return {
        "calls": len(rows),
        "mean_saved_cycles": mean(row["saved_cycles"] for row in rows),
    }


def describe(rows):
    peaks = [row["peak_held"] for row in rows]
    eligible = [row for row in rows if row["overlap_samples"]]
    lows = sorted(row["min_free_before"] for row in eligible)
    minimum = lows[0] if lows else None
    minimum_group = [r for r in eligible if r["min_free_before"] == minimum]
    other = [r for r in eligible if r["min_free_before"] != minimum]
    buckets = {}
    for row in eligible:
        buckets.setdefault(row["min_free_before"], []).append(row)
    # Quantiles give equal weight to each observed call, regardless of how
    # many integer destinations it allocates during its retention interval.
    example_keys = (
        "call",
        "call_pc",
        "category",
        "site_occurrence",
        "saved_cycles",
        "peak_held",
        "min_held",
        "min_pc",
        "min_tick",
        "min_free_before",
        "min_free_after",
    )
    return {
        **gains(rows),
        "peak_held_histogram": dict(sorted(Counter(peaks).items())),
        "held_arches_histogram": dict(
            sorted(Counter(r["held_arches"] for r in rows).items())
        ),
        "peak_held_max": max(peaks),
        "peak_held_median": median(peaks),
        "b_rename_samples": sum(r["b_rename_samples"] for r in rows),
        "overlap_samples": sum(r["overlap_samples"] for r in rows),
        "overlap_calls": len(eligible),
        "calls_without_overlap": len(rows) - len(eligible),
        "b_rejects": sum(r["b_rejects"] for r in rows),
        "committed_b_rejects": sum(r["committed_b_rejects"] for r in rows),
        "overlap_rejects": sum(r["overlap_rejects"] for r in rows),
        "wrong_path_renames": sum(r["wrong_path_renames"] for r in rows),
        "wrong_path_rejects": sum(r["wrong_path_rejects"] for r in rows),
        "foreign_hold_samples": sum(r["foreign_hold_samples"] for r in rows),
        "min_free_before": minimum,
        "p05_free_before_nearest_rank": (
            lows[ceil(0.05 * len(lows)) - 1] if lows else None
        ),
        "median_free_before": median(lows) if lows else None,
        "min_free_after": (
            min(row["min_free_after"] for row in eligible)
            if eligible
            else None
        ),
        "minimum_group": gains(minimum_group),
        "other_overlap_calls": gains(other),
        "minimum_examples": [
            {k: r[k] for k in example_keys} for r in minimum_group[:3]
        ],
        "gain_by_min_free_before": {
            free: gains(group) for free, group in sorted(buckets.items())
        },
    }


def save_summary(rows, batch):
    rows = list(rows)
    if Counter(r["category"] for r in rows) != EXPECTED:
        raise ValueError("Incomplete SoPlex test.mps call categories")
    for number, row in enumerate(rows, 1):
        if (
            row["call"] != number
            or row["saved_cycles"] != row["sw_cycles"] - row["hw_cycles"]
            or not 0 <= row["peak_held"] <= 12
            or not 0 <= row["overlap_samples"] <= row["b_rename_samples"]
        ):
            raise ValueError(f"Invalid call or pressure counts at {number}")
        before, after = row["min_free_before"], row["min_free_after"]
        if row["overlap_samples"]:
            if (
                before is None
                or after is None
                or before != after + 1
                or after < 0
                or not 1 <= row["min_held"] <= row["peak_held"]
            ):
                raise ValueError(f"Invalid successful allocation at {number}")
        elif any(x is not None for x in (before, after, row["min_held"])):
            raise ValueError(
                f"Low watermark without an eligible request at {number}"
            )

    report = {
        "status": "PASS",
        "overall": describe(rows),
        "by_category": {
            category: describe([r for r in rows if r["category"] == category])
            for category in EXPECTED
        },
    }
    with (batch / "pressure-calls.csv").open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    spec.write_result(batch / "summary.json", report)
    return report
