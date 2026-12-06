# SPDX-License-Identifier: BSD-3-Clause
"""Compare ordinal/site/kind-matched retire windows for measured protected SPEC functions."""

import csv
import gzip
import json
import sys
from bisect import bisect_right
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

from prefix_summary import (
    read_counts,
    tally,
)

root = Path(__file__).resolve().parent / "spec-a"
sets = {
    "current": ["new-sw", "new-off", "new-on"],
    "old": ["old-sw", "old-hw"],
    "all": ["old-sw", "old-hw", "new-sw", "new-off", "new-on"],
}
group = sys.argv[1]
labels = sets[group]
for workload in ["calculix", "soplex"]:
    top = root / workload
    totals = {
        l: json.loads((top / l / "case-summary.json").read_text())
        for l in labels
    }
    rows = 0
    sums = {l: 0 for l in labels}
    hist = Counter()
    off_on = Counter()
    with ExitStack() as stack:
        streams = [
            csv.DictReader(
                stack.enter_context(
                    gzip.open(top / l / "windows.csv.gz", "rt")
                )
            )
            for l in labels
        ]
        out = csv.writer(
            stack.enter_context(
                gzip.open(top / f"paired-{group}.csv.gz", "wt", newline="")
            )
        )
        out.writerow(["call_pc", "occurrence", "category", *labels])
        for entries in zip(*streams, strict=True):
            keys = {
                tuple(row[k] for k in ("call_pc", "occurrence", "category"))
                for row in entries
            }
            if len(keys) != 1:
                raise ValueError(
                    f"{workload}: different invocation identity {keys}"
                )
            values = [int(row["cycles"]) for row in entries]
            out.writerow([*next(iter(keys)), *values])
            paired = dict(zip(labels, values, strict=True))
            if group == "all":
                hist[
                    (paired["new-sw"] - paired["new-on"])
                    - (paired["old-sw"] - paired["old-hw"])
                ] += 1
            if "new-on" in labels:
                off_on[paired["new-off"] - paired["new-on"]] += 1
            for l, v in paired.items():
                sums[l] += v
            rows += 1
    for l in labels:
        if rows != totals[l]["calls"] or sums[l] != totals[l]["window_cycles"]:
            raise ValueError(f"{workload}/{l}: inconsistent counts")
    pairs = []
    for l in labels:
        if l.endswith("sw"):
            continue
        sw = l.split("-")[0] + "-sw"
        delta = sums[sw] - sums[l]
        retired = {
            k: totals[sw][k] - totals[l][k]
            for k in ("instructions", "loads", "stores")
        }
        if retired["instructions"] != rows * 81:
            raise ValueError(
                f"{workload}/{l}: unexpected guest instruction delta {retired}"
            )
        if l != "new-on" and (
            retired["loads"] != rows * 24 or retired["stores"] != rows * 24
        ):
            raise ValueError(
                f"{workload}/{l}: unexpected memory-instruction delta {retired}"
            )
        pairs.append(
            dict(
                sw=sw,
                hw=l,
                calls=rows,
                mean_sw=sums[sw] / rows,
                mean_hw=sums[l] / rows,
                mean_saved=delta / rows,
                percent_saved=100 * delta / sums[sw],
                window_saved=delta,
                whole_saved=totals[sw]["whole_cycles"]
                - totals[l]["whole_cycles"],
                retired_instruction_deltas=retired,
            )
        )
    report = dict(workload=workload, totals=totals, pairs=pairs)
    if "new-on" in labels:
        m5out = top / "new-on/hw/m5out"
        full = read_counts(m5out)["full"]
        events = list(csv.DictReader((m5out / "prefix-events.csv").open()))
        with gzip.open(top / "new-on/windows.csv.gz", "rt") as stream:
            windows = [
                (int(r["start_tick"]), int(r["end_tick"]))
                for r in csv.DictReader(stream)
            ]
        starts = [a for a, b in windows]
        bucket = {"inside": [], "boundary": [], "outside": []}
        for event in events:
            tick = int(event["tick"])
            i = bisect_right(starts, tick) - 1
            if i >= 0 and windows[i][0] < tick < windows[i][1]:
                kind = "inside"
            elif i >= 0 and tick in windows[i]:
                kind = "boundary"
            else:
                kind = "outside"
            bucket[kind].append(event)
        report["new_off_minus_on_histogram"] = dict(sorted(off_on.items()))
        report["prefix_events"] = {
            "whole": full,
            **{k: tally(v) for k, v in bucket.items()},
        }
        for key, inst in [("loads", "LOAD"), ("stores", "SAVE")]:
            hw_count = sum(v["retire"] for v in full[inst].values())
            observed = totals["new-sw"][key] - totals["new-on"][key]
            if observed != rows * 24 - hw_count:
                raise ValueError(
                    f"{workload}: {key} delta {observed}, {hw_count} retired {inst} events"
                )
    if group == "all":
        p = {v["hw"]: v for v in pairs}
        report["new_minus_old_savings_histogram"] = dict(sorted(hist.items()))
        report["new_minus_old_saved_per_call"] = (
            p["new-on"]["mean_saved"] - p["old-hw"]["mean_saved"]
        )
    (top / f"summary-{group}.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    print(workload, group, pairs, flush=True)
