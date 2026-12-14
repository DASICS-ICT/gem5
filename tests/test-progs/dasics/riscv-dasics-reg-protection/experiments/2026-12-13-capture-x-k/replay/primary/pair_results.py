# SPDX-License-Identifier: BSD-3-Clause
"""Check and pair one or more workloads across a full or partial X/K grid.

All endpoint metrics are in cycles. Pair savings are baseline minus variant.
In effects.csv the formula is applied independently to each column. Counter
differences use the same signs as cycle differences (positive means fewer).
Counts cover the entire audited run, including wrong-path attempts except
where explicitly restricted to retired operations. Each K applies to one
integer protection generation, not to an aggregate across the workload.
"""

import argparse
import csv
import json
import sys
from collections import (
    Counter,
    defaultdict,
)
from itertools import (
    combinations,
    product,
)
from pathlib import Path

HERE = Path(__file__).resolve().parent
BATCH = HERE.parent
sys.path[:0] = [str(HERE), str(BATCH)]
import run
from audit import audit

CYCLES = ("roi", "gate", "outside")
BANK_EVENTS = (
    "try",
    "deny",
    "wait",
    "reserve",
    "refund",
    "charge",
    "keep",
    "retain",
    "orphan",
    "ready",
    "permit",
    "issue",
    "wb",
    "retire",
    "owner_commit",
    "send",
    "complete",
    "issued_early",
    "wb_early",
)
DELTA_EVENTS = (
    "charge",
    "retire",
    "keep",
    "refund",
    "send",
    "permit",
    "issue",
    "wb",
    "owner_commit",
    "load",
    "forward",
    "committed_wb_early",
)
DELTA = CYCLES + tuple(
    bank + "_" + key for bank in ("G", "F") for key in DELTA_EVENTS
)


def read(path):
    with path.open(newline="") as f:
        yield from csv.DictReader(f)


def windows(case, verified):
    raw = list(read(case / "windows.csv"))
    assert len(raw) == verified["calls"]
    values = []
    for n, row in enumerate(raw, 1):
        assert int(row["call"]) == n
        start, end = int(row["start_tick"]), int(row["end_tick"])
        stop = (
            int(raw[n]["start_tick"])
            if n < len(raw)
            else verified["exit_tick"]
        )
        assert start <= end <= stop
        assert not (start % 500 or end % 500 or stop % 500)
        assert (end - start) // 500 == int(row["window_cycles"])
        values.append(
            dict(
                start=start // 500,
                stop=end // 500,
                gate=(end - start) // 500,
                outside=(stop - end) // 500,
                period=(stop - start) // 500,
            )
        )
    assert sum(x["period"] for x in values) == verified["full_cycles"]
    assert sum(x["gate"] for x in values) == verified["window_cycles"]
    assert (
        sum(x["outside"] for x in values) == verified["outside_windows_cycles"]
    )
    return values


def committed_breakdown(case, counts):
    """Connect borrower and restore events to retired records without using PC."""
    committed = {"SAVE": {}, "borrower": {}, "LOAD": {}}
    by_bank = Counter()
    for row in read(case / "m5out/committed.csv"):
        kind = row["kind"]
        if kind not in committed:
            continue
        sn, bank = int(row["sn"]), row["bank"]
        assert bank in ("G", "F") and sn not in committed[kind]
        committed[kind][sn] = bank
        by_bank[bank, kind] += 1
    table = defaultdict(dict)
    banks = {}
    forwarded = Counter()
    forwarded_retired = set()
    loads = set()
    with (case / "xk.csv").open() as stream:
        next(stream)
        for row in csv.DictReader(stream):
            name = row["event"]
            sn = int(row["save"])
            if name == "reserve":
                banks[sn] = row["bank"]
            elif name in ("issue", "wb", "retire", "owner_commit"):
                table[sn][name] = int(row["tick"])
                if name == "retire":
                    assert committed["SAVE"][sn] == banks[sn]
                if name == "owner_commit":
                    assert (
                        committed["borrower"][int(row["owner"])] == banks[sn]
                    )
            elif name == "forward":
                # A forwarded load may be replayed or squashed. Count raw
                # attempts and distinct retired LOADs using a forward separately.
                bank, load = banks[sn], int(row["owner"])
                forwarded[bank] += 1
                if load in committed["LOAD"]:
                    assert committed["LOAD"][load] == bank
                    forwarded_retired.add((bank, load))
            elif name == "load":
                assert sn not in loads
                loads.add(sn)
    assert loads == committed["LOAD"].keys()
    assert sum(forwarded.values()) == counts["forward"]
    extra = Counter()
    for sn, ev in table.items():
        if "owner_commit" not in ev:
            continue
        bank = banks[sn]
        extra[bank, "committed_issue_early"] += int(ev["issue"] < ev["retire"])
        extra[bank, "committed_wb_early"] += int(ev["wb"] < ev["retire"])
    result = {}
    for b in ("G", "F"):
        values = {k: counts[b + "_" + k] for k in BANK_EVENTS}
        assert values["reserve"] == values["refund"] + values["charge"]
        assert values["charge"] == values["keep"] + values["retire"]
        assert by_bank[b, "SAVE"] == values["retire"]
        assert by_bank[b, "borrower"] == values["owner_commit"]
        for term in ("peak_active", "peak_budget", "peak_charged"):
            values[term] = counts[term + "_" + b]
        values.update(
            load=by_bank[b, "LOAD"],
            forward=forwarded[b],
            retired_load_with_forward=sum(
                fb == b for fb, _ in forwarded_retired
            ),
            committed_issue_early=extra[b, "committed_issue_early"],
            committed_wb_early=extra[b, "committed_wb_early"],
            issued_without_owner_commit=values["issue"]
            - values["owner_commit"],
            wb_without_owner_commit=values["wb"] - values["owner_commit"],
        )
        result[b] = values
    return result


def measure(case, manifest):
    # verify() re-reads config.ini, the model's effective policy header,
    # commit markers, guest outputs, stored endpoints and every call window.
    verified = run.verify(case, manifest, resume=True)
    counts = audit(case)
    assert verified["retired_save"] == counts["retire"]
    assert verified["retired_borrower"] == counts["owner_commit"]
    assert verified["retired_load"] == counts["load"]
    version, work = manifest["version"], manifest["workload"]
    env = manifest["xk_env"]
    enabled = version != "OFF"
    result = dict(
        workload=work,
        version=version,
        calls=verified["calls"],
        enabled=int(enabled),
        release=env["XK_RELEASE"] if enabled else "off",
        x=env["XK_X"] if enabled else "",
        k=env["XK_K"] if enabled else "",
        guest_policy=manifest["guest_policy"],
        roi=verified["full_cycles"],
        gate=verified["window_cycles"],
        outside=verified["outside_windows_cycles"],
        references=verified["qemu_matches"],
        loads_after_final_gate=verified["loads_after_last_gate"],
    )
    assert result["roi"] == result["gate"] + result["outside"]
    for k in (
        "reserve",
        "refund",
        "charge",
        "keep",
        "retain",
        "ready",
        "permit",
        "issue",
        "wb",
        "retire",
        "owner_commit",
        "load",
        "send",
        "complete",
        "forward",
        "blocked_owners",
        "wait",
        "ordinary",
        "wait_squash",
        "peak_same_tick_G",
        "g_generations",
        "g_at_least_3",
    ):
        result[k] = counts[k]
    banks = committed_breakdown(case, counts)
    for b, values in banks.items():
        result.update({b + "_" + k: v for k, v in values.items()})
    for k in DELTA_EVENTS:
        if k in result:
            assert result[k] == result["G_" + k] + result["F_" + k], (case, k)
    return result, windows(case, verified)


def comparisons(work, data):
    for base, variant in combinations(data, 2):
        a, b = data[base], data[variant]
        row = dict(workload=work, baseline=base, variant=variant)
        for key in DELTA:
            delta = a[key] - b[key]
            row[key + "_saved"] = delta
            if key in CYCLES:
                row[key + "_saved_pct"] = (
                    100 * delta / a[key] if a[key] else ""
                )
        assert row["roi_saved"] == row["gate_saved"] + row["outside_saved"]
        yield row


def contrasts():
    # A positive interaction means the later level increases the gain
    # from switching the first factor. U denotes unlimited integer loans.
    for x, k in product("01", "23U"):
        yield "release", "", x, k, [f"R{x}{k}"], [f"C{x}{k}"]
    for mode, k in product("RC", "23U"):
        yield "x", mode, "0->1", k, [f"{mode}0{k}"], [f"{mode}1{k}"]
    for k in "23U":
        yield (
            "release_x",
            "",
            "0->1",
            k,
            [f"R1{k}", f"C0{k}"],
            [f"C1{k}", f"R0{k}"],
        )
    for low, high in (("2", "3"), ("3", "U"), ("2", "U")):
        label = f"{low}->{high}"
        for mode, x in product("RC", "01"):
            yield "k", mode, x, label, [mode + x + low], [mode + x + high]
        for x in "01":
            yield (
                "release_k",
                "",
                x,
                label,
                ["C" + x + low, "R" + x + high],
                ["C" + x + high, "R" + x + low],
            )
        for mode in "RC":
            yield (
                "x_k",
                mode,
                "0->1",
                label,
                [mode + "1" + low, mode + "0" + high],
                [mode + "1" + high, mode + "0" + low],
            )
        yield (
            "release_x_k",
            "",
            "0->1",
            label,
            ["C1" + low, "R1" + high, "C0" + high, "R0" + low],
            ["C1" + high, "R1" + low, "C0" + low, "R0" + high],
        )


def effects(work, data):
    for factor, mode, x, k, plus, minus in contrasts():
        if not set(plus + minus) <= data.keys():
            continue
        row = dict(
            workload=work,
            effect=factor,
            mode=mode,
            x=x,
            k=k,
            formula=" + ".join(plus) + " - " + " - ".join(minus),
        )
        for key in DELTA:
            row[key] = sum(data[v][key] for v in plus) - sum(
                data[v][key] for v in minus
            )
        assert row["roi"] == row["gate"] + row["outside"]
        yield row


def summarize(work, versions):
    data, by_call = {}, {}
    for case, manifest in run.cases([work], versions):
        tag = manifest["version"]
        print("Verifying", tag, work, flush=True)
        data[tag], by_call[tag] = measure(case, manifest)
    n = data[versions[0]]["calls"]
    assert all(v["calls"] == n for v in data.values())
    summary = dict(workload=work, calls=n)
    summary.update({v: data[v]["roi"] for v in versions})
    for field in CYCLES:
        best = min(row[field] for row in data.values())
        summary["best_" + field] = " ".join(
            v for v in versions if data[v][field] == best
        )
        summary["min_" + field] = best
    for a, b in (("OFF", "C0U"), ("R0U", "C0U"), ("C0U", "C03")):
        if a in data and b in data:
            for field in CYCLES:
                summary[f"{b}_saved_vs_{a}_{field}"] = (
                    data[a][field] - data[b][field]
                )
    calls = []
    for j in range(n):
        row = {"workload": work, "call": j + 1}
        for v in versions:
            row.update({v + "_" + k: t for k, t in by_call[v][j].items()})
        calls.append(row)
    return dict(
        overview=[summary],
        measurements=list(data.values()),
        calls=calls,
        comparisons=list(comparisons(work, data)),
        effects=list(effects(work, data)),
    )


def main():
    if not __debug__:
        raise RuntimeError("Run without -O to enable independent checks")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workloads", nargs="+", default=run.WORKLOADS)
    parser.add_argument(
        "--versions", nargs="+", choices=run.VERSIONS, default=run.VERSIONS
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="New directory, absolute or relative to B/results",
    )
    args = parser.parse_args()
    if len(set(args.workloads)) != len(args.workloads):
        parser.error("Duplicate workload")
    versions = [v for v in run.VERSIONS if v in args.versions]
    if len(versions) != len(args.versions) or len(versions) < 2:
        parser.error("Select at least two distinct versions")
    root = (BATCH / "results").resolve()
    out = (root / args.output).resolve()
    if not out.is_relative_to(root) or out.exists():
        parser.error("Choose a new directory under B/results")
    tables = defaultdict(list)
    for work in args.workloads:
        for name, records in summarize(work, versions).items():
            tables[name].extend(records)
    out.mkdir(parents=True, exist_ok=False)
    for name, records in tables.items():
        if records:
            run.save_csv(out / f"{name}.csv", records)
        print(name, len(records), flush=True)
    print("All pairs verified:", out, flush=True)


if __name__ == "__main__":
    main()
