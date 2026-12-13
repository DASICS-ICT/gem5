# SPDX-License-Identifier: BSD-3-Clause
"""Independently locate and compare the historical 228 chroma adds.

Run after all five chroma experiments. Reads only the three raw CSV traces
per version. All times are cycles relative to that call's start retirement.
"""

import csv
from collections import (
    Counter,
    defaultdict,
)
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent
# Complement of capture_saved_arch == 18 in the previous batch's
# results/chroma_add.csv. Keep the cohort fixed across policies.
EXCLUDED = {
    1,
    2,
    3,
    9,
    17,
    25,
    41,
    49,
    57,
    65,
    81,
    89,
    97,
    105,
    121,
    129,
    137,
    145,
    161,
    169,
    177,
    185,
    201,
    209,
    217,
    225,
    241,
    249,
}
COHORT = sorted(set(range(1, 257)) - EXCLUDED)
TARGET = 0xB754E
OFFSET = 193
BODY = 0xB7430
CHECK = {
    -34: 0xB762C,
    -13: 0xB751C,
    -9: 0xB752C,
    -2: 0xB7548,
    -1: 0xB754C,
    0: TARGET,
    1: 0xB7550,
    2: 0xB7552,
    3: 0xB7554,
    4: 0xB7556,
    46: 0xB75CC,
    47: 0xB75CE,
}
MODES = ("sw", "off", "retire", "s0", "all")


def read(path):
    with path.open() as f:
        yield from csv.DictReader(f)


def cycles(tick):
    t = int(tick)
    assert t % 500 == 0
    return t // 500


def audit(mode, signatures):
    base = ROOT / mode / "chroma" / "m5out"
    marks, saves, owners = defaultdict(list), {}, {}
    for r in read(base / "committed.csv"):
        sn = int(r["sn"])
        if r["kind"] == "marker":
            marks[r["label"]].append((sn, cycles(r["tick"])))
        elif r["kind"] == "SAVE":
            assert sn not in saves
            saves[sn] = r
        elif r["kind"] == "borrower":
            assert sn not in owners
            owners[sn] = r
    assert all(
        len(marks[k]) == 256 for k in ("start", "body", "return_gate", "end")
    )
    if mode in ("sw", "off"):
        assert not saves and not owners

    # Start at the committed body marker, not a SAVE. Software gates can
    # change the number of pre-body instructions and the global path hash.
    start_call = {sn: c for c, (sn, _) in enumerate(marks["body"], 1)}
    body, target_rows, stage_pc = [], {}, {}
    call = None
    for r in read(base / "path.csv"):
        sn = int(r["sn"])
        if sn in start_call:
            assert call is None
            call = start_call[sn]
            body = []
        if call is None or r["kind"] in ("S", "L"):
            continue
        if sn != marks["return_gate"][call - 1][0]:
            body.append(r)
            continue
        if call in COHORT:
            assert len(body) == 1884 and int(body[0]["pc"], 0) == BODY
            start = int(body[0]["ordinal"])
            assert int(r["ordinal"]) == start + len(body)
            assert all(
                int(x["ordinal"]) == start + j for j, x in enumerate(body)
            )
            sig = tuple((x["pc"], x["upc"], x["op"]) for x in body)
            assert signatures.setdefault(call, sig) == sig, (mode, call)
            hits = [j for j, x in enumerate(body) if int(x["pc"], 0) == TARGET]
            assert hits[:2] == [82, OFFSET], (mode, call, hits)
            for rel, pc in CHECK.items():
                x = body[hits[1] + rel]
                assert int(x["pc"], 0) == pc
                stage_pc[x["sn"]] = x["pc"]
                target_rows[call, rel] = x
                if x["kind"] == "B":
                    stage_pc[x["save"]] = x["pc"]
        call = None
    assert call is None and len(target_rows) == len(COHORT) * len(CHECK)

    # Synthetic SAVE times come from Rename, never from a fetch offset.
    stages = {}
    with (base / "timeline.csv").open() as f:
        rows = csv.reader(f)
        assert next(rows)[:4] == ["tick", "stage", "sn", "pc"]
        for tick, kind, sn, pc, owner, _ in rows:
            if sn in stage_pc:
                assert stage_pc[sn] == pc
                assert (sn, kind) not in stages, (mode, sn, kind)
                stages[sn, kind] = cycles(tick)
                if int(owner):
                    assert kind == "R" and saves[int(sn)]["owner"] == owner

    measured = {}
    for c in COHORT:
        t, b, ret, end = (
            marks[k][c - 1][1] for k in ("start", "body", "return_gate", "end")
        )
        a = dict(entry=b - t, gate=end - t, body=ret - b, tail=end - ret)
        for rel, pc in CHECK.items():
            x = target_rows[c, rel]
            sn = x["sn"]
            rn = stages[sn, "R"]
            issue, wb, commit = (
                cycles(x["issue"]),
                stages[sn, "W"],
                cycles(x["tick"]),
            )
            assert rn == cycles(x["rename"]) <= issue < wb <= commit
            assert b <= commit <= ret
            label = "ordinary"
            if x["kind"] == "B":
                save = saves[int(x["save"])]
                owner = owners[int(sn)]
                assert save["owner"] == sn and int(x["save"]) + 1 == int(sn)
                assert save["bank"] == owner["bank"] == "G"
                assert save["phys"] == owner["phys"] == x["dst"].strip()[1:]
                assert save["pc"] == owner["pc"] == x["pc"]
                s = cycles(save["tick"])
                assert stages[x["save"], "R"] <= rn and s <= commit
                label = "x" + save["arch"]
                if rel == 0:
                    assert owner["arch"] == "12"
                    a["save"] = s - t
                    if mode in ("retire", "s0"):
                        assert label == "x18" and issue == s + 1
            else:
                assert x["kind"] == "G" and int(sn) not in owners
            if rel == 0:
                assert x["op"] == "c_add"
                a.update(
                    source=label,
                    rename=rn - t,
                    issue=issue - t,
                    wb=wb - t,
                    retire=commit - t,
                    post=ret - commit,
                )
            a[rel] = wb - t
        if mode in ("retire", "s0"):
            assert a["source"] == "x18"
        for pred, user in (
            (-34, -13),
            (-13, -1),
            (-1, 0),
            (0, 1),
            (1, 3),
            (2, 3),
            (3, 4),
            (46, 47),
        ):
            src = target_rows[c, user]
            assert target_rows[c, pred]["dst"].strip() in src["src"].split()
            assert a[pred] <= cycles(src["issue"]) - t
        measured[c] = a
    return measured


def main():
    assert len(COHORT) == 228
    paths = {}
    runs = {m: audit(m, paths) for m in MODES}
    new = runs["all"]
    assert len(paths) == len(new) == 228
    print(
        "Validated 228 x 5 dynamic c.add instances, body PC/op/uPC paths identical."
    )
    for m in MODES:
        group = list(runs[m].values())
        print(
            m,
            "dest source",
            dict(Counter(x["source"] for x in group)),
            "mean gate-relative cycles",
            {
                k: round(mean(x[k] for x in group), 4)
                for k in ("rename", "issue", "wb", "retire", "gate")
            },
        )
    for name in sorted({x["source"] for x in new.values()}):
        sub = [x for x in new.values() if x["source"] == name]
        if name == "ordinary":
            print("all", name, len(sub), "no associated SAVE")
            continue
        for k in ("issue", "wb", "retire"):
            delta = [x[k] - x["save"] for x in sub]
            print(
                "all",
                name,
                k,
                "relative to own SAVE",
                "before/equal/after",
                sum(d < 0 for d in delta),
                delta.count(0),
                sum(d > 0 for d in delta),
                "min/mean/max",
                min(delta),
                round(mean(delta), 4),
                max(delta),
            )
    for m in MODES[:-1]:

        def leads(key):
            return [runs[m][c][key] - new[c][key] for c in COHORT]

        print(m, "minus all, 228 paired means")
        for key in ("rename", "issue", "wb", "retire", "gate"):
            vals = leads(key)
            print(
                key,
                round(mean(vals), 4),
                "faster/tied/slower",
                sum(x > 0 for x in vals),
                vals.count(0),
                sum(x < 0 for x in vals),
            )
        segments = {k: sum(leads(k)) for k in ("entry", "body", "tail")}
        assert sum(segments.values()) == sum(leads("gate"))
        assert sum(leads("retire")) + sum(leads("post")) + segments[
            "tail"
        ] == sum(leads("gate"))
        print(
            "gate totals",
            segments,
            "gate",
            sum(leads("gate")),
            "start to target retirement",
            sum(leads("retire")),
            "target retirement to return_gate",
            sum(leads("post")),
        )
        print(
            "WB lead by PC",
            {hex(pc): round(mean(leads(i)), 4) for i, pc in CHECK.items()},
        )
    assert (
        sum(runs["retire"][c]["gate"] - runs["s0"][c]["gate"] for c in COHORT)
        == -7356
    )
    print(
        "PASS historical 228 baseline gate delta and independent stage accounting"
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with Python assertions enabled.")
    main()
