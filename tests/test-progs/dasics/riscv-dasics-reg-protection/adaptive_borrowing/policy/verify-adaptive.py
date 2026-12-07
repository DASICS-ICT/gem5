# SPDX-License-Identifier: BSD-3-Clause
"""Validate the shared counter and compare the three lending policies."""

import argparse
import csv
import json
import os
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATASETS = {"program": "input.program 5", "dryer": "dryer.jpg 2"}
POLICIES = ("0", "1", "adaptive")
CLOCK = 500


def need(value, detail):
    if not value:
        raise ValueError(detail)


def read_csv(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows):
    need(rows, f"empty output {path}")
    with path.open("w", newline="") as stream:
        w = csv.DictWriter(stream, list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def replay(rows):
    """Feedback is observed before Rename but visible to decisions in T+2."""
    score = 2
    current_cycle = -1
    starting_score = 2
    decisions = {}
    labels = {}
    last_decision_cycle = -1
    for row in rows:
        event = row["event"]
        pc = int(row["pc"], 0)
        sn, tick, cycle, initial, choice, used, before, after, free, sq = (
            int(row[k])
            for k in (
                "owner_sn",
                "tick",
                "cycle",
                "decision_cycle",
                "choice",
                "decision_score",
                "before",
                "after",
                "free",
                "squashed",
            )
        )
        need(
            tick == CLOCK * cycle
            and cycle >= current_cycle
            and sn > 0
            and pc != 0,
            row,
        )
        if cycle > current_cycle:
            current_cycle = cycle
            starting_score = score
        if event == "decision":
            need(
                sn not in decisions
                and last_decision_cycle != cycle
                and cycle == initial,
                row,
            )
            need(
                used == starting_score and before == score and after == score,
                row,
            )
            need(choice == int(used >= 2) and free == 0 and sq == 0, row)
            decisions[sn] = (pc, initial, used, choice)
            last_decision_cycle = cycle
        else:
            need(
                event in ("train", "skip")
                and sn not in labels
                and decisions.get(sn) == (pc, initial, used, choice),
                row,
            )
            need(cycle == initial + 1 and last_decision_cycle != cycle, row)
            need(free >= 0 and before == score, row)
            need((event == "skip") == bool(sq) and sq in (0, 1), row)
            expected = (
                score if sq else max(0, min(3, score + (1 if free else -1)))
            )
            need(after == expected, row)
            score = after
            labels[sn] = (event, free, after)
    need(
        decisions.keys() == labels.keys(),
        "every decision needs exactly one following-cycle sample",
    )
    return decisions, labels


def classify(root, policy, result):
    event_log = read_csv(root / "adaptive.csv")
    if policy == "adaptive":
        decisions, labels = replay(event_log)
        need(decisions, "no eligible integer request")
    else:
        need(not event_log, "unexpected adaptive decisions in a fixed run")
        decisions, labels = {}, {}
    begin = {}
    terminal = {}
    injected = {}
    prefix = read_csv(root / "m5out/prefix-events.csv")
    for r in prefix:
        if r["stage"] == "inject" and r["kind"] == "SAVE":
            owner = int(r["owner"])
            need(r["bank"] == "G" and owner not in injected, r)
            injected[owner] = (int(r["pc"], 0), int(r["tick"]))
    wait = read_csv(root / "wait.csv")
    saves = {}
    ordinary_delays = Counter()
    reasons = Counter()
    for r in wait:
        sn = int(r["owner_sn"])
        event = r["event"]
        pc = int(r["pc"], 0)
        tick, cycle, first, elapsed, free = (
            int(r[k])
            for k in ("tick", "cycle", "first_cycle", "elapsed", "free")
        )
        need(
            tick == CLOCK * cycle
            and cycle - first == elapsed
            and elapsed >= 0,
            r,
        )
        if event == "start":
            need(
                sn not in begin
                and elapsed == 0
                and free == 0
                and policy != "0",
                r,
            )
            begin[sn] = (pc, cycle)
        elif event in ("save", "squash", "ordinary"):
            need(sn not in terminal, r)
            if event == "save":
                need(free == 0, r)
                saves[sn] = (pc, tick)
            if sn in begin:
                start_pc, start_cycle = begin[sn]
                need(
                    start_cycle == first
                    and (pc == start_pc or (event == "squash" and pc == 0)),
                    r,
                )
                if event != "squash":
                    need(elapsed >= 1, r)
                if event == "ordinary":
                    need(free > 0, r)
                    ordinary_delays[elapsed] += 1
                reasons[event] += 1
            else:
                need(event == "save" and elapsed == 0 and policy != "1", r)
            terminal[sn] = (event, cycle)
        else:
            raise ValueError(str(r))
    need(
        begin.keys() <= terminal.keys() and saves == injected,
        "probe and wait outcomes disagree",
    )
    if policy == "adaptive":
        need(
            terminal.keys() == decisions.keys(),
            "unpaired adaptive opportunity",
        )
        for sn, (pc, cycle, used, delay) in decisions.items():
            if delay:
                need(begin.get(sn) == (pc, cycle), sn)
            else:
                need(
                    sn not in begin and saves.get(sn) == (pc, CLOCK * cycle),
                    sn,
                )
    need(
        result["save_injected"] == len(injected),
        "SAVE injection count mismatch",
    )
    trained = [
        (decisions[sn][3], int(free > 0))
        for sn, (e, free, _) in labels.items()
        if e == "train"
    ]
    counters = dict(
        opportunities=len(terminal),
        choose_immediate=len(terminal) - len(begin),
        choose_wait=len(begin),
        wait_to_ordinary=sum(ordinary_delays.values()),
        ordinary_after_one=ordinary_delays[1],
        ordinary_after_more=sum(ordinary_delays.values()) - ordinary_delays[1],
        wait_to_save=reasons["save"],
        wait_squashed=reasons["squash"],
        wait_identity_checked=len(begin) == sum(reasons.values()),
        trained=len(trained),
        skipped=len(labels) - len(trained),
        correct_next_free=sum(a == b for a, b in trained),
    )
    need(counters["wait_identity_checked"], counters)
    return counters, decisions, labels, terminal


def main(batch, reference, output):
    detail = []
    event_rows = []
    for ds, title in DATASETS.items():
        baselines = {
            r["policy"]: r
            for r in read_csv(reference / "delay-sweep.csv")
            if r["input"] == title
        }
        ref = int(baselines["off"]["gate_to_exit_cycles"])
        controls = [
            int(baselines[p]["gate_to_exit_cycles"]) for p in ("0", "1")
        ]
        for policy in POLICIES:
            case = batch / ds / policy
            result = json.loads((case / "result.json").read_text())
            need(
                result["status"] == "PASS"
                and result["policy"] == policy
                and result["dataset"] == ds,
                result,
            )
            if policy != "adaptive":
                old = baselines[policy]
                for k in (
                    "gate_to_exit_cycles",
                    "gate_cycles",
                    "whole_program_cycles",
                    "post_return_cycles",
                    "save_injected",
                    "save_retired",
                    "load_retired",
                ):
                    need(
                        result[k] == int(old[k]),
                        f"{ds}/{policy}: reference mismatch {k}",
                    )
            counts, decs, labels, ends = classify(case, policy, result)
            total = result["gate_to_exit_cycles"]
            out = dict(
                input=title,
                policy=policy,
                gate_cycles=result["gate_cycles"],
                post_return_cycles=result["post_return_cycles"],
                gate_to_exit_cycles=total,
                whole_program_cycles=result["whole_program_cycles"],
                saved_vs_0=controls[0] - total,
                saved_vs_1=controls[1] - total,
                saved_vs_off=ref - total,
                saved_vs_off_pct=100 * (ref - total) / ref,
                **{
                    k: result[k]
                    for k in (
                        "save_injected",
                        "save_retired",
                        "load_injected",
                        "load_retired",
                        "body_borrowers",
                    )
                },
                **counts,
            )
            detail.append(out)
            for sn, (pc, c, score, choice) in decs.items():
                e, free, after = labels[sn]
                resolve, ec = ends[sn]
                event_rows.append(
                    dict(
                        input=title,
                        owner_sn=sn,
                        pc=hex(pc),
                        first_cycle=c,
                        initial_score=score,
                        choice=choice,
                        sample=e,
                        free_next=free,
                        score_after=after,
                        resolution=resolve,
                        elapsed_to_resolution=ec - c,
                    )
                )
    write_csv(output / "adaptive-comparison.csv", detail)
    write_csv(output / "adaptive-opportunities.csv", event_rows)
    for r in detail:
        print(
            r["input"],
            r["policy"],
            r["gate_to_exit_cycles"],
            r["saved_vs_0"],
            r["choose_wait"],
            r["wait_to_ordinary"],
            r["save_retired"],
            r["load_retired"],
        )
    return detail


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, default=HERE)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = args.output or args.batch
    output.mkdir(parents=True, exist_ok=True)
    main(args.batch, Path(os.environ["DASICS_DELAY_BATCH"]), output)
