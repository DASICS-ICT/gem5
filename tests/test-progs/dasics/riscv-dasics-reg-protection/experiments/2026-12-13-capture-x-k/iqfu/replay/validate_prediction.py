# SPDX-License-Identifier: BSD-3-Clause
"""Freeze the previous C12/C13 cohort before opening direct IQ observations.

Run with --old-only to make predictions using only the completed x/K run.
The comparison reports missing samples and disagreements, rather than
conditioning cohort membership on the new results. No output files are made.
"""

import argparse
import csv
import heapq
from collections import (
    Counter,
    defaultdict,
)
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "20261213-capture-x-k-01"
MODES = ("C12", "C13")
TARGETS = (1229, 1240, 1243, 1244, 1256, 1257)
KEY = (1243, 1256)
EXPECTED_LAGS = (2, 23, 0, 25)
MEM = {"c_swsp", "sw", "c_sdsp", "lw", "c_ld", "c_ldsp", "lh", "lhu", "ld"}


@dataclass(slots=True)
class Op:
    sn: int
    pc: str
    op: str
    renamed: int
    issued: int
    preds: tuple
    wb: int | None = None


def cycle(tick):
    result, rem = divmod(int(tick), 500)
    if rem:
        raise ValueError(f"unaligned tick {tick}")
    return result


def read(path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream)


def previous_calls():
    # This previously exported table already restricts calls to the 228
    # frozen in the original s0 study. Only use the C13 third charge.
    rows = [
        r
        for r in read(OLD / "chroma/results/charges.csv")
        if r["mode"] == "C13" and r["rank"] == "3"
    ]
    assert len(rows) == len({r["call"] for r in rows}) == 228
    group = {int(r["call"]): r for r in rows if r["offset"] == "306"}
    assert len(group) == 189
    return group


def previous_bodies(mode, group):
    base = OLD / "primary" / mode / "chroma/m5out"
    starts, ends = {}, {}
    for row in read(base / "committed.csv"):
        if row["kind"] == "marker":
            if row["label"] == "body":
                starts[row["sn"]] = len(starts) + 1, cycle(row["tick"])
            elif row["label"] == "return_gate":
                ends[row["sn"]] = len(ends) + 1
    assert len(starts) == len(ends) == 256
    bodies, wb = {}, {}
    call = None
    with (base / "path.csv").open(newline="") as stream:
        path = csv.reader(stream)
        assert (
            next(path)
            == (
                "tick sn pc kind owner save restore ordinal digest "
                "rename issue upc op src dst"
            ).split()
        )
        for r in path:
            sn = r[1]
            if r[3] in ("S", "L"):
                continue
            if sn in starts:
                call, base_cycle = starts[sn]
                if call not in group:
                    call = None
                    continue
                body = bodies[call] = []
                start = int(r[7])
                written = {}
            if call is None:
                continue
            if sn in ends:
                assert ends[sn] == call and len(body) == 1884
                call = None
                continue
            offset = len(body)
            assert int(r[7]) == start + offset
            if mode == "C13" and offset == 306:
                q = group[call]
                assert q["owner"] == sn and q["save"] == r[5]
                assert r[2] == q["pc"] == "0xb7552" and r[3] == "B"
            src, dst = r[13].split(), r[14].split()
            deps = tuple(written[s] for s in src if s in written)
            if offset in KEY:
                assert len(deps) == len(src) == 2
            inst = Op(
                int(sn),
                r[2],
                r[12],
                cycle(r[9]) - base_cycle,
                cycle(r[10]) - base_cycle,
                deps,
            )
            if dst:
                wb[sn] = inst, base_cycle
            for tag in dst:
                written[tag] = offset
            body.append(inst)
    assert bodies.keys() == group.keys()
    with (base / "timeline.csv").open(newline="") as stream:
        timeline = csv.reader(stream)
        assert next(timeline)[:4] == ["tick", "stage", "sn", "pc"]
        for tick, stage, sn, pc, *_ in timeline:
            if stage == "W" and sn in wb:
                inst, origin = wb[sn]
                assert inst.pc == pc and inst.wb is None
                inst.wb = cycle(tick) - origin
    return bodies


def wait(body, i):
    inst = body[i]
    return inst.issued - max(body[j].wb for j in inst.preds)


def freeze():
    group = previous_calls()
    by_mode = {m: previous_bodies(m, group) for m in MODES}
    members = []
    for c in sorted(group):
        lags = tuple(wait(by_mode[m][c], i) for i in KEY for m in MODES)
        if lags == EXPECTED_LAGS:
            members.append(c)
    print(
        f"Old cohort: {len(members)} of {len(group)}. Calls in ascending order"
    )
    print(",".join(map(str, members)), flush=True)
    if len(members) != 169:
        raise ValueError(
            "previous workload or historical selection has changed"
        )
    return {(m, c): forecast(by_mode[m][c]) for m in MODES for c in members}


def forecast(body):
    """Reconstruct the old issue decisions before consulting new traces.

    Input times here are Rename and memory writeback only. FirstMatch
    dispatch precedes issue slot return. The two integer units per IQ
    each accept ALU, multiply and non-pipelined 20-cycle divide.
    """
    enters = defaultdict(list)
    done, q, pred, assigned = {}, {}, {}, {}
    for j, inst in enumerate(body):
        assert j == 0 or inst.sn > body[j - 1].sn
        if inst.op in MEM:
            done[j] = inst.wb
        else:
            enters[inst.renamed + 2].append(j)
        if j in TARGETS:
            pred[j] = dict(
                pc=inst.pc,
                op=inst.op,
                rename=inst.renamed,
                dispatch=inst.renamed + 2,
                hol=0,
                hol1243=0,
                own_busy=0,
                behind_busy=0,
            )
    waiting = set()
    ready = defaultdict(list)
    used = [0] * 4
    pools = [[] for _ in used]
    for t in range(min(enters), max(enters) + 1024):
        for j in enters[t]:
            slot = next(n for n in range(4) if used[n] < 18)
            q[j] = slot
            used[slot] += 1
            waiting.add(j)
            if j in pred:
                pred[j]["iq"] = slot
        for j in tuple(waiting):
            if all(p in done and done[p] <= t for p in body[j].preds):
                waiting.remove(j)
                op = body[j].op
                kind = op if op in ("divw", "mulw") else "alu"
                heapq.heappush(ready[kind], j)
                if j in pred:
                    pred[j]["ready"] = t
        pools = [
            [release for release in pool if release > t] for pool in pools
        ]
        blocked = set()
        while True:
            heads = [
                (r[0], k) for k, r in ready.items() if r and k not in blocked
            ]
            if not heads:
                break
            j, kind = min(heads)
            pool = pools[q[j]]
            if len(pool) == 2:
                blocked.add(kind)
                if j in pred:
                    pred[j]["own_busy"] += 1
                # A blocked class does not try its younger instructions,
                # including those assigned to other queues with free FUs.
                for tail in ready[kind]:
                    if tail == j or tail not in pred:
                        continue
                    if len(pools[q[tail]]) == 2:
                        pred[tail]["behind_busy"] += 1
                    else:
                        pred[tail]["hol"] += 1
                        pred[tail]["hol1243"] += int(j == 1243)
                continue
            pool.append(t + (20 if kind == "divw" else 1))
            used[q[j]] -= 1
            chosen = heapq.heappop(ready[kind])
            assert chosen == j
            assigned[j] = t
            done[j] = t + {"divw": 20, "mulw": 3, "alu": 1}[kind]
            if j in pred:
                pred[j].update(issue=t, wb=done[j], wait=t - pred[j]["ready"])
        if len(done) == len(body):
            break
    # These assertions concern only the *old* trace used for prediction.
    assert len(assigned) == 1478
    assert all(body[j].issued == t for j, t in assigned.items())
    for j, p in pred.items():
        assert body[j].wb == p["wb"]
        assert p["wait"] == p["own_busy"] + p["hol"] + p["behind_busy"]
    return pred


def patterns(series, title):
    print(title, "ordered offsets", *TARGETS)
    for mode in MODES:
        rows = [row for (m, _), row in series.items() if m == mode]
        print(mode, len(rows), "complete calls")
        for key in ("iq", "wait"):
            counts = Counter(
                tuple(row[j][key] for j in TARGETS) for row in rows
            )
            print(" ", key, counts.most_common())
        ids = ("wait", "hol", "hol1243", "own_busy", "behind_busy")
        print(" ", "#1256", *ids)
        print(
            " ",
            Counter(
                tuple(row[1256].get(k) for k in ids) for row in rows
            ).most_common(),
        )
        print(
            " ",
            "sum(hol1243 on #1256):",
            sum(r[1256]["hol1243"] for r in rows),
        )


def compare(expected, path):
    data = defaultdict(dict)
    errors = defaultdict(list)
    keys = {
        "mode",
        "call",
        "offset",
        "pc",
        "op",
        "rename",
        "dispatch",
        "ready",
        "issue",
        "wb",
        "iq",
        "fu",
        "hol",
        "hol1243",
        "own_busy",
        "wait",
    }
    for row in read(path):
        if not keys <= row.keys():
            raise ValueError(f"Missing columns: {sorted(keys-row.keys())}")
        key = row["mode"], int(row["call"])
        j = int(row["offset"])
        if key not in expected or j not in TARGETS:
            continue
        if j in data[key]:
            errors[key].append(f"duplicate #{j}")
            continue
        predicted = expected[key][j]
        record = {}
        for name in (*predicted, "fu"):
            if name == "behind_busy" and name not in row:
                continue
            try:
                if name == "pc":
                    record[name] = hex(int(row[name], 0))
                elif name == "op":
                    record[name] = row[name]
                else:
                    record[name] = int(row[name])
            except (ValueError, TypeError):
                errors[key].append(f"#{j} invalid {name}={row[name]!r}")
                break
            if name != "fu" and record[name] != predicted[name]:
                errors[key].append(
                    f"#{j} {name} old={predicted[name]} observed={record[name]}"
                )
        else:
            data[key][j] = record

    complete, paired, observed = {}, [], Counter()
    for key in expected:
        if missing := sorted(set(TARGETS) - data[key].keys()):
            errors[key].append(f"missing {missing}")
            continue
        mode, _ = key
        rows = complete[key] = data[key]
        d0, d1 = rows[1229], rows[1240]
        same = d0["iq"] == d1["iq"]
        overlap = max(
            0, min(d0["wb"], d1["wb"]) - max(d0["issue"], d1["issue"])
        )
        if same and overlap and d0["fu"] == d1["fu"]:
            errors[key].append(
                "overlapping divides reported the same physical FU"
            )
        head, target = rows[1243], rows[1256]
        blocks = target["hol1243"]
        directly = blocks > 0
        possible = max(
            0,
            min(head["issue"], target["issue"])
            - max(head["ready"], target["ready"]),
        )
        if not 0 <= blocks <= min(target["hol"], possible):
            errors[key].append("inconsistent #1243 HOL overlap")
        observed[mode, "same_div_iq"] += int(same)
        observed[mode, "overlap_different_fu_same_iq"] += int(
            same and overlap > 0 and d0["fu"] != d1["fu"]
        )
        observed[mode, "max_div_issue_to_wb_overlap"] = max(
            overlap, observed[mode, "max_div_issue_to_wb_overlap"]
        )
        observed[mode, "direct_1243_block"] += int(directly)
        observed[mode, "target_wait"] += target["wait"]
        observed[mode, "target_strict_hol"] += target["hol"]
        observed[mode, "target_hol1243"] += blocks
        observed[mode, "target_own_busy"] += target["own_busy"]
        observed[mode, "target_residual"] += (
            target["wait"] - target["hol"] - target["own_busy"]
        )
        for j, r in rows.items():
            if r["wait"] != r["issue"] - r["ready"]:
                errors[key].append(f"#{j} inconsistent wait")
            if not 0 <= r["hol"] + r["own_busy"] <= r["wait"]:
                errors[key].append(f"#{j} inconsistent lost cycles")
    for mode, c in expected:
        if mode != MODES[0] or not all((m, c) in complete for m in MODES):
            continue
        paired.append(c)
    patterns(complete, "Direct observations")
    for mode in MODES:
        print(mode, {k: v for (m, k), v in observed.items() if m == mode})
    direct = [c for c in paired if complete["C13", c][1256]["hol1243"] > 0]
    missed = sorted(set(paired) - set(direct))
    affected = sorted({c for _, c in errors})
    print("Paired coverage:", len(paired), "/", len(expected) // 2)
    print("C13 directly blocked by #1243:", len(direct), "/", len(paired))
    print("Pairs without C13 direct evidence:", missed)
    print("Pairs with any missing data or prediction discrepancy:", affected)
    for (mode, c), problems in sorted(errors.items()):
        print("EXCEPTION", mode, c, ":", "; ".join(problems))
    print(
        "All six targets matched for both modes:",
        len(paired) - len(set(paired) & set(affected)),
        "/",
        len(expected) // 2,
    )
    print(
        "Coverage or disagreement is reported independently of cohort selection."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--old-only",
        action="store_true",
        help="freeze and summarize old predictions only",
    )
    parser.add_argument(
        "--targets", type=Path, default=HERE / "results/targets.csv"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable Python assertions for old-trace validation")
    expected = freeze()
    patterns(expected, "Old predictions")
    if not args.old_only:
        compare(expected, args.targets)


if __name__ == "__main__":
    main()
