# SPDX-License-Identifier: BSD-3-Clause
"""Pair H.264 calls on the same input and replay the shared counter clock by clock."""

import argparse
import filecmp
import json
import os
import runpy
import statistics
import sys
from bisect import bisect_left
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASE = HERE.parents[1]
sys.path.insert(0, str(CASE / "borrow_delay_sweep"))
from function_trace import read_json as get_json
from function_trace import read_rows as read_csv
from function_trace import require as need
from h264 import (
    marks,
    stat,
)

POLICIES = ("0", "1", "adaptive")
NAMES = {"dct": 256, "dist": 1}


def compare_retirement(case, reference, name, exact):
    """Fixed controls must match cycle for cycle; adaptive runs retire the same code."""
    out, old = case / "m5out", reference / "m5out"
    counts = get_json(out / "retired-pcs.json")
    expected = get_json(old / "retired-pcs.json")
    if "body" in counts:
        expected["body"] = expected.pop(f"b_h264_{name}")
    need(counts == expected, f"Different retired markers: {case}")
    need(stat(out, "simInsts") == stat(old, "simInsts"), case)
    current, previous = marks(out), marks(old)
    need(
        [p for _, p in current] == [p for _, p in previous]
        and current[0] == previous[0],
        f"Retirement sequence or first gate differs: {case}",
    )
    if exact:
        need(
            current == previous
            and stat(out, "system.cpu.numCycles")
            == stat(old, "system.cpu.numCycles"),
            case,
        )
        for subpath in (
            "wait.csv",
            "m5out/prefix-events.csv",
            "m5out/borrower-retire.csv",
        ):
            need(
                filecmp.cmp(
                    case / subpath, reference / subpath, shallow=False
                ),
                case / subpath,
            )


def window_details(case, result, expected_calls):
    rows = read_csv(case / "windows.csv")
    need(len(rows) == result["calls"] == expected_calls, "call count")
    pairs = []
    for n, r in enumerate(rows, 1):
        first, last, cycles = (
            int(r[k]) for k in ("start_tick", "end_tick", "cycles")
        )
        need(
            int(r.get("occurrence", r.get("call"))) == n
            and last - first == 500 * cycles
            and cycles >= 0,
            r,
        )
        need(not pairs or first >= pairs[-1][1], r)
        pairs.append((first, last, cycles))
    need(sum(x[2] for x in pairs) == result["gate_sum_cycles"], "window sum")
    need(pairs[0][0] == result["first_gate_tick"], "start")
    need(
        result["guest_exit_tick"] - pairs[0][0]
        == 500 * result["gate_to_exit_cycles"],
        "end",
    )
    prefixes = read_csv(case / "m5out/prefix-events.csv")
    owner_rows = read_csv(case / "m5out/borrower-retire.csv")
    saves = {
        e["owner"]: e
        for e in prefixes
        if e["kind"] == "SAVE" and e["stage"] == "retire"
    }
    need(len(saves) == result["save_retired"], "distinct retired save owners")
    need(
        len(owner_rows) == result["all_retired_borrowers"],
        "distinct retired borrowers",
    )
    need(
        not any(e["bank"] != "G" for e in prefixes if e["kind"] == "SAVE"),
        "unexpected floating borrow; generalize fixed-wait event-bank accounting",
    )
    ends = [p[1] for p in pairs]
    body_bounds = {}
    for e in owner_rows:
        s = saves[e["sn"]]
        tick = int(e["tick"])
        need(
            s["pc"] == e["pc"]
            and s["bank"] == e["bank"]
            and int(s["tick"]) <= tick,
            e,
        )
        index = bisect_left(ends, tick)
        # The workload runner separately checked each borrower PC against the ELF's B range.
        if index < len(pairs) and pairs[index][0] <= tick <= pairs[index][1]:
            body_bounds.setdefault(index + 1, []).append(e["pc"])
    return pairs, body_bounds


def analyze(batch, output, previous, real, policy_tools):
    audit = runpy.run_path(str(policy_tools / "verify-adaptive.py"))
    write_csv = audit["write_csv"]
    output.mkdir(parents=True, exist_ok=True)
    comparisons, paired, samples, scores, verdicts = [], [], [], [], {}
    for name, n in NAMES.items():
        info, windows, owners = {}, {}, {}
        for p in POLICIES:
            case = batch / name / p
            r = get_json(case / "result.json")
            need(r["policy"] == p and r["calls"] == n, case)
            compare_retirement(
                case,
                (
                    previous / name / p
                    if p != "adaptive"
                    else real / f"h264-{name}" / "on"
                ),
                name,
                p != "adaptive",
            )
            digest = f"protected-{name}-checks.csv"
            expected = real / f"h264-{name}" / "ref/work" / digest
            need(
                filecmp.cmp(case / "work" / digest, expected, shallow=False)
                and len(expected.read_bytes().splitlines()) == n,
                case,
            )
            if "affected_calls" not in r:
                r["affected_calls"] = r["body_calls_with_borrowers"]
            if p != "adaptive":
                old = get_json(previous / name / p / "result.json")
                for k in (
                    "gate_sum_cycles",
                    "gate_to_exit_cycles",
                    "whole_cycles",
                    "save_injected",
                    "save_retired",
                    "load_injected",
                    "load_retired",
                    "all_retired_borrowers",
                    "body_borrowers",
                    "calls",
                    "first_gate_tick",
                    "guest_exit_tick",
                ):
                    need(r[k] == old[k], (name, p, k, r[k], old[k]))
            if p == "adaptive" and not read_csv(case / "adaptive.csv"):
                need(
                    not read_csv(case / "wait.csv")
                    and r["save_injected"] == 0,
                    case,
                )
                counts, decisions, labels, terminal = audit["classify"](
                    case, "0", r
                )
            else:
                counts, decisions, labels, terminal = audit["classify"](
                    case, p, r
                )
            windows[p], owners[p] = window_details(case, r, n)
            info[p] = {**r, **counts}
            if p == "adaptive":
                by_score = Counter()
                for sn, (pc, cycle, state, choice) in decisions.items():
                    kind, free, after = labels[sn]
                    fate, resolved = terminal[sn]
                    samples.append(
                        dict(
                            workload=name,
                            owner_sn=sn,
                            pc=hex(pc),
                            cycle=cycle,
                            score=state,
                            choice=choice,
                            feedback=kind,
                            free_next=free,
                            score_after=after,
                            resolution=fate,
                            elapsed=resolved - cycle,
                        )
                    )
                    by_score[state, choice, fate] += 1
                for (state, choice, fate), count in sorted(by_score.items()):
                    scores.append(
                        dict(
                            workload=name,
                            score=state,
                            choice=choice,
                            outcome=fate,
                            count=count,
                        )
                    )
        sw = get_json(previous / name / "sw" / "result.json")
        off = get_json(previous / name / "off" / "result.json")
        best = min(info[p]["gate_to_exit_cycles"] for p in ("0", "1"))
        for p in POLICIES:
            r = info[p]
            summary = dict(
                workload=name,
                policy=p,
                calls=n,
                gate_sum_cycles=r["gate_sum_cycles"],
                gate_mean_cycles=r["gate_sum_cycles"] / n,
                gate_to_exit_cycles=r["gate_to_exit_cycles"],
                whole_cycles=r["whole_cycles"],
                saved_vs_fixed0=info["0"]["gate_to_exit_cycles"]
                - r["gate_to_exit_cycles"],
                saved_vs_fixed1=info["1"]["gate_to_exit_cycles"]
                - r["gate_to_exit_cycles"],
                extra_vs_better_fixed_cycles=r["gate_to_exit_cycles"] - best,
                extra_vs_better_fixed_pct=100
                * (r["gate_to_exit_cycles"] - best)
                / best,
                gate_mean_saved_vs_fixed0=(
                    info["0"]["gate_sum_cycles"] - r["gate_sum_cycles"]
                )
                / n,
                gate_mean_saved_vs_fixed1=(
                    info["1"]["gate_sum_cycles"] - r["gate_sum_cycles"]
                )
                / n,
                historical_sw_exit_saved=sw["gate_to_exit_cycles"]
                - r["gate_to_exit_cycles"],
                historical_off_exit_saved=off["gate_to_exit_cycles"]
                - r["gate_to_exit_cycles"],
            )
            for k in (
                "save_injected",
                "save_retired",
                "load_injected",
                "load_retired",
                "body_borrowers",
                "affected_calls",
                "opportunities",
                "choose_immediate",
                "choose_wait",
                "wait_to_ordinary",
                "ordinary_after_one",
                "ordinary_after_more",
                "wait_to_save",
                "wait_squashed",
                "trained",
                "skipped",
                "correct_next_free",
            ):
                summary[k] = r[k]
            comparisons.append(summary)
        section = []
        for i in range(n):
            cost = {p: windows[p][i][2] for p in POLICIES}
            row = dict(
                workload=name,
                occurrence=i + 1,
                fixed0=cost["0"],
                fixed1=cost["1"],
                adaptive=cost["adaptive"],
                fixed0_minus_adaptive=cost["0"] - cost["adaptive"],
                fixed1_minus_adaptive=cost["1"] - cost["adaptive"],
                adaptive_window_retired_borrowers=len(
                    owners["adaptive"].get(i + 1, [])
                ),
            )
            paired.append(row)
            section.append(row)

        def compare_windows(key):
            values = [row[key] for row in section]
            return dict(
                faster=sum(v > 0 for v in values),
                equal=values.count(0),
                slower=sum(v < 0 for v in values),
                total=sum(values),
                mean=sum(values) / n,
                median=statistics.median(values),
                minimum=min(values),
                maximum=max(values),
            )

        verdicts[name] = dict(
            better_fixed=[
                p for p in ("0", "1") if info[p]["gate_to_exit_cycles"] == best
            ],
            extra_cycles_adaptive=info["adaptive"]["gate_to_exit_cycles"]
            - best,
            vs_fixed0_windows=compare_windows("fixed0_minus_adaptive"),
            vs_fixed1_windows=compare_windows("fixed1_minus_adaptive"),
        )
    write_csv(output / "comparison.csv", comparisons)
    write_csv(output / "paired-windows.csv", paired)
    write_csv(output / "adaptive-opportunities.csv", samples)
    write_csv(output / "score-outcomes.csv", scores)
    # Include rare choice/outcome combinations alongside the first decisions.
    examples = []
    for name in NAMES:
        observed = set()
        for index, row in enumerate(
            r for r in samples if r["workload"] == name
        ):
            pair = (row["choice"], row["resolution"])
            if index < 5 or pair not in observed:
                examples.append(dict(ordinal=index + 1, **row))
            observed.add(pair)
    write_csv(output / "decision-examples.csv", examples)
    (output / "conclusions.json").write_text(
        json.dumps(verdicts, indent=2) + "\n"
    )
    print(json.dumps(verdicts, indent=2))
    return comparisons, verdicts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument(
        "--output",
        type=Path,
        help="Directory for regenerated tables (default: batch)",
    )
    args = parser.parse_args()
    previous = (
        os.environ.get("DASICS_FUNCTION_DELAY_BATCH")
        or os.environ["DASICS_DELAY_BATCH"]
    )
    analyze(
        args.batch.resolve(),
        (args.output or args.batch).resolve(),
        Path(previous).resolve(),
        Path(os.environ["DASICS_REAL_BATCH"]).resolve(),
        HERE.parent / "policy",
    )
