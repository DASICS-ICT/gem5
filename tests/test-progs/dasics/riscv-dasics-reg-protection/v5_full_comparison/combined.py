# SPDX-License-Identifier: BSD-3-Clause
"""Combine five simulator/gate variants using the declared timing window for each workload."""

import csv
import gzip
import json
from bisect import (
    bisect_left,
    bisect_right,
)
from math import isclose
from pathlib import Path

from prefix_summary import (
    read_counts,
    tally,
)

BATCH = Path(__file__).resolve().parent
REPO = next(
    p for p in BATCH.parents if (p / "configs/spec/spec_platform.py").is_file()
)
VARIANTS = ("old-sw", "old-hw", "new-sw", "new-off", "new-on")
SPEC = {
    "calculix": ("_gfortran_string_len_trim", 93148, "len-trim"),
    "soplex": ("strtok", 9596, "strtok"),
    "bwaves": ("pow", 139392, "pow"),
}


def read(path):
    return json.loads(path.read_text())


def table(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def check(condition, text):
    if not condition:
        raise ValueError(text)


def counts(row, scope, tree):
    for kind in ("SAVE", "LOAD"):
        for stage in ("inject", "retire"):
            row[f"{scope}_{kind.lower()}_{stage}"] = sum(
                tree[kind][bank][stage] for bank in ("G", "F")
            )


def basic(workload, function, calls, metric, means, archive):
    old, off, current = (
        means["old-sw"] - means["old-hw"],
        means["new-sw"] - means["new-off"],
        means["new-sw"] - means["new-on"],
    )
    return dict(
        workload=workload,
        function=function,
        calls=calls,
        window=metric,
        **{
            k.replace("-", "_") + "_cycles_per_call": means[k]
            for k in VARIANTS
        },
        current_saved=current,
        current_saved_pct=100 * current / means["new-sw"],
        old_saved=old,
        old_saved_pct=100 * old / means["old-sw"],
        current_minus_old_saved=current - old,
        current_off_saved=off,
        borrowing_extra_saved=current - off,
        archived_nov_saved=archive,
        current_minus_archived_nov_saved=current - archive,
    )


def stdio_rows():
    rows = table(BATCH / "stdio-comparison.csv")
    # Read the six archive sizes rather than assuming a platform-specific length list.
    archive = (
        REPO
        / "tests/test-progs/dasics/riscv-dasics-memcpy/experiments/2026-11-26-memcpy-roi.csv"
    )
    expected = {
        (f'memcpy-{r["bytes"]}', int(r["calls"])) for r in table(archive)
    }
    expected.update({("printf", 1024), ("printf", 4096)})
    check(
        len(rows) == len(expected) == 14
        and {(r["case"], int(r["calls"])) for r in rows} == expected,
        "stdio case/size mismatch",
    )
    locations = {
        (r["case"], int(r["calls"])): r["result"]
        for r in table(BATCH / "stdio/new-on/measurements/summary.csv")
    }
    for item in rows:
        name, n = item["case"], int(item["calls"])
        means = {
            v: float(item[v.replace("-", "_") + "_cycles_per_call"])
            for v in VARIANTS
        }
        row = basic(
            name,
            name.split("-")[0],
            n,
            "warm_call_batch_roi",
            means,
            float(item["archive_saved"]),
        )
        check(
            isclose(
                row["current_saved"], float(item["new_saved"]), abs_tol=1e-8
            ),
            name,
        )
        probe = read_counts((BATCH / locations[name, n]).parent / "m5out")
        counts(row, "timed", probe["roi"])
        counts(row, "whole", probe["full"])
        for kind in ("save", "load"):
            for stage in ("inject", "retire"):
                reported = item[
                    kind
                    + "_"
                    + ("injected" if stage == "inject" else "retired")
                ]
                check(
                    row[f"timed_{kind}_{stage}"] == int(reported),
                    f"{name} mismatched {kind} {stage}",
                )
        yield row


def bwaves_counts(work, n):
    on_dir = work / "new-on"
    full = read_counts(on_dir / "m5out")["full"]
    events = table(on_dir / "m5out/prefix-events.csv")
    with gzip.open(on_dir / "calls.csv.gz", "rt") as stream:
        windows = [
            (int(r["start_tick"]), int(r["end_tick"]))
            for r in csv.DictReader(stream)
        ]
    check(
        len(windows) == n
        and all(a < b for a, b in windows)
        and all(r <= l for (_, r), (l, _) in zip(windows, windows[1:])),
        "bwaves window order",
    )
    starts, ends = zip(*windows)
    inside, boundary = [], []
    for event in events:
        tick = int(event["tick"])
        i = bisect_right(starts, tick) - 1
        end = bisect_left(ends, tick)
        if (i >= 0 and starts[i] == tick) or (end < n and ends[end] == tick):
            boundary.append(event)
        elif i >= 0 and tick < ends[i]:
            inside.append(event)
    return dict(whole=full, inside=tally(inside), boundary=tally(boundary))


def spec_rows():
    for name, (function, n, short) in SPEC.items():
        case = REPO / f"tests/test-progs/spec/riscv-{name}"
        archive = read(case / f"experiments/2026-11-26-{short}-summary.json")
        check(archive["status"] == "PASS", name + " historical archive")
        if name != "bwaves":
            work = BATCH / "spec-a" / name
            report = read(work / "summary-all.json")
            groups, probe = report["totals"], report["prefix_events"]
            for v in VARIANTS:
                check(groups[v]["calls"] == n, f"{name}/{v} bad call count")
                mode = "sw" if v.endswith("sw") else "hw"
                result = read(work / v / mode / "result.json")
                check(
                    result["status"] == "PASS", f"{name}/{v} SPEC verification"
                )
        else:
            work = BATCH / name
            groups = read(work / "current/summary.json") | read(
                work / "old/summary.json"
            )
            numerical = {"bwaves.out", "bwaves2.out", "bwaves3.out"}
            for v in VARIANTS:
                result = read(work / v / "result.json")
                check(
                    groups[v]["call_count"] == n
                    and result["status"] == "PASS"
                    and result["steps"] == 1
                    and {a["file"] for a in result["comparisons"]} == numerical
                    and all(
                        a["status"] == "PASS" and a["returncode"] == 0
                        for a in result["comparisons"]
                    )
                    and sum(
                        cnt
                        for k, cnt in result["retired_pcs"].items()
                        if k.startswith("call_")
                    )
                    == n,
                    f"bwaves/{v}: one-step output or call coverage",
                )
            check(
                read(work / "all-summary.json")["calls"] == n,
                "bwaves five-way paired count",
            )
            probe = bwaves_counts(work, n)
        check(set(groups) == set(VARIANTS), name + " missing variant")
        means = {v: groups[v]["window_cycles"] / n for v in VARIANTS}
        row = basic(
            name,
            function,
            n,
            "retired_call_to_resume",
            means,
            archive["window"]["mean_saved_cycles"],
        )
        for scope, field in [
            ("timed", "inside"),
            ("boundary", "boundary"),
            ("whole", "whole"),
        ]:
            counts(row, scope, probe[field])
        if name == "bwaves":
            for k, kind in [
                ("numStoreInsts", "save"),
                ("numLoadInsts", "load"),
                ("numInsts", None),
            ]:
                key = "system.cpu.commitStats0." + k
                delta = (
                    groups["new-sw"]["stats"][key]
                    - groups["new-on"]["stats"][key]
                )
                expected = (
                    n * 81
                    if kind is None
                    else n * 24 - row[f"whole_{kind}_retire"]
                )
                check(
                    delta == expected,
                    f"bwaves {k}: observed {delta}, expected {expected}",
                )
        yield row


def main():
    rows = [*stdio_rows(), *spec_rows()]
    check(len(rows) == 17, "expected 17 results")
    path = BATCH / "combined.csv"
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.with_suffix(".tmp").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    path.with_suffix(".tmp").replace(path)
    print(f"PASS {len(rows)} rows at {path}")


if __name__ == "__main__":
    main()
