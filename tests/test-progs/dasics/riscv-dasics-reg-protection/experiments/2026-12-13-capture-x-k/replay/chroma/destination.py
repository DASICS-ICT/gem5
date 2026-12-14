# SPDX-License-Identifier: BSD-3-Clause
"""Identify the instructions that spend each of the first three charges."""

import csv
from collections import (
    Counter,
    defaultdict,
)
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
targets = list(csv.DictReader((HERE / "results/targets.csv").open()))


def table(mode):
    root = HERE.parent / "primary" / mode / "chroma"
    sample = {int(r["call"]): r for r in targets if r["mode"] == mode}
    assert len(sample) == 228
    reserved = {}
    costs = {}
    events = defaultdict(dict)
    with (root / "xk.csv").open() as f:
        next(f)
        for r in csv.DictReader(f):
            sn = r["save"]
            if r["event"] == "reserve":
                reserved[sn] = r
            if r["event"] == "charge" and r["bank"] == "G":
                costs[sn] = r
            if r["event"] in (
                "keep",
                "ready",
                "permit",
                "issue",
                "wb",
                "retire",
                "owner_commit",
                "send",
            ):
                events[sn][r["event"]] = int(r["tick"]) // 500
    windows = list(csv.DictReader((root / "windows.csv").open()))
    call = 0
    owner = {}
    with (root / "m5out/path.csv").open() as f:
        for r in csv.DictReader(f):
            if r["pc"] == "0xb7430" and r["kind"] in ("G", "B"):
                call += 1
                body = int(r["ordinal"])
            if r["kind"] == "B":
                owner[r["save"]] = (
                    call,
                    int(r["ordinal"]) - body,
                    r["pc"],
                    r["op"],
                    r["sn"],
                )
    assert call == 256
    generation = sorted({int(r["gen"]) for r in costs.values()})
    assert len(generation) == 256
    index = {g: i for i, g in enumerate(generation, 1)}
    data = []
    for sn, c in costs.items():
        i = index[int(c["gen"])]
        rank = int(c["c"])
        if i not in sample or rank > 3:
            continue
        d = reserved[sn]
        e = events[sn]
        origin = int(windows[i - 1]["start_tick"]) // 500
        offset, op = "", ""
        if sn in owner:
            call, offset, pc, op, oid = owner[sn]
            assert i == call and d["pc"] == pc and d["owner"] == oid
        else:
            assert "owner_commit" not in e
        data.append(
            dict(
                mode=mode,
                call=i,
                rank=rank,
                reg="x" + c["arch"],
                save=sn,
                owner=d["owner"],
                pc=d["pc"],
                offset=offset,
                op=op,
                committed=int(sn in owner),
                canceled=int("keep" in e),
                inject=int(d["tick"]) // 500 - origin,
                charge=int(c["tick"]) // 500 - origin,
                **{
                    k: e[k] - origin if k in e else ""
                    for k in [
                        "ready",
                        "permit",
                        "issue",
                        "wb",
                        "retire",
                        "owner_commit",
                        "send",
                    ]
                },
                gate=int(windows[i - 1]["window_cycles"]),
            )
        )
    counts = Counter(
        (r["rank"], r["reg"], r["offset"], r["pc"], r["op"], r["committed"])
        for r in data
    )
    assert len(data) == (456 if mode[-1] == "2" else 684)
    return data, [
        dict(
            mode=mode,
            rank=k[0],
            reg=k[1],
            offset=k[2],
            pc=k[3],
            op=k[4],
            committed=k[5],
            n=n,
        )
        for k, n in counts.most_common()
    ]


if __name__ == "__main__":
    labels = list(
        dict.fromkeys(r["mode"] for r in targets if r["mode"] != "OFF")
    )
    with ProcessPoolExecutor(max_workers=5) as pool:
        groups = list(pool.map(table, labels))
    for j, out in enumerate(("charges", "charges_by_pc")):
        data = [v for group in groups for v in group[j]]
        with (HERE / "results" / (out + ".csv")).open("x") as f:
            w = csv.DictWriter(f, fieldnames=data[0], lineterminator="\n")
            w.writeheader()
            w.writerows(data)
        print(out, len(data))
