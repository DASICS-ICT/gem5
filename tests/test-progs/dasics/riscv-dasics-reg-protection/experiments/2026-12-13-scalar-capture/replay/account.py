# SPDX-License-Identifier: BSD-3-Clause
"""Count abandoned SAVE attempts separately from retired pairs."""

import gzip
import re
import sys
from bisect import bisect_right
from collections import (
    Counter,
    defaultdict,
)
from concurrent.futures import ProcessPoolExecutor

from compare import (
    HERE,
    MODES,
    WORK,
    cycles,
    export,
    rows,
)


def profile(key):
    version, work = key
    d = HERE / version / work / "m5out"
    starts = []
    committed = {}
    loads = []
    for e in rows(d / "committed.csv"):
        if e["kind"] == "marker" and e["label"] == "start":
            starts.append(int(e["sn"]))
        elif e["kind"] == "SAVE":
            committed[int(e["sn"])] = e
        elif e["kind"] == "LOAD":
            loads.append(e)
    status = defaultdict(dict)
    fields = re.compile(rb"(\w+)=(0x[a-f0-9]+|\d+)")
    records = re.compile(
        rb"^ *(\d+): \S+: (PRF|FPR) (save-(?:capture|resident|retire|cancel|retain|send|complete|free)|borrow-release) tid=0 (.*)$"
    )
    with gzip.open(d / "events.gz", "rb") as file:
        for line in file:
            if b" save-" not in line and b" borrow-release " not in line:
                continue
            m = records.match(line)
            if not m:
                continue
            pairs = {k.decode(): int(v, 0) for k, v in fields.findall(m[4])}
            kind = m[3].decode()
            sn = pairs["save" if kind == "borrow-release" else "sn"]
            state = status[sn]
            assert kind not in state, (key, sn, kind)
            state[kind] = int(m[1])
            if kind == "save-resident":
                state.update(
                    reg=("G" if m[2] == b"PRF" else "F") + str(pairs["arch"]),
                    addr=hex(pairs["addr"]),
                    gen=pairs["gen"],
                )
            if kind == "save-retain":
                state["branch"] = pairs.get("branch")
    assert all("save-retire" in status[s] for s in committed)
    assert all(s in committed for s, x in status.items() if "save-retire" in x)
    starts.sort()
    attempts = []
    by_slot = defaultdict(list)
    for sn, x in sorted(status.items()):
        if "save-retire" not in x and "save-cancel" not in x:
            continue
        call = bisect_right(starts, sn)
        live = sn in committed
        assert live != ("save-cancel" in x)
        if live:
            e = committed[sn]
            assert int(e["tick"]) == x["save-retire"]
            assert x["reg"] == e["bank"] + e["arch"] and x["addr"] == e["ea"]
            assert x["save-capture"] <= x["borrow-release"]
            if version == "all":
                assert x["save-capture"] == x["save-resident"]
            if version == "retire":
                assert x["borrow-release"] >= x["save-retire"]
        if not live and "save-resident" in x:
            by_slot[call, x["addr"]].append(sn)
        item = dict(
            workload=work,
            mode=version,
            call=call,
            save_sn=sn,
            reg=x.get("reg"),
            slot=x.get("addr"),
            retired=int(live),
            capture_tick=x.get("save-capture"),
            handoff_tick=x.get("save-resident"),
            permit_tick=x.get("borrow-release"),
            retire_tick=x.get("save-retire"),
            cancel_tick=x.get("save-cancel"),
            retain_tick=x.get("save-retain"),
            branch=x.get("branch"),
            free_tick=x.get("save-free"),
            send_tick=x.get("save-send"),
            ack_tick=x.get("save-complete"),
        )
        attempts.append(item)
    X = [
        x
        for x in attempts
        if not x["retired"] and x["handoff_tick"] is not None
    ]
    slot_matches = 0
    for e in loads:
        call = bisect_right(starts, int(e["sn"]))
        found = by_slot[call, e["ea"]]
        if len(found) == 1:
            x = status[found[0]]
            if x.get("save-complete", int(e["tick"])) < int(e["tick"]):
                slot_matches += 1
    released_late = sum(
        r["permit_tick"] >= r["retire_tick"] for r in attempts if r["retired"]
    )
    rec = dict(
        workload=work,
        mode=version,
        retired=len(committed),
        retired_loads=len(loads),
        retired_permitted_before_retire=len(committed) - released_late,
        canceled=sum(not x["retired"] for x in attempts),
        canceled_after_handoff=len(X),
        retained_after_handoff=sum(x["retain_tick"] is not None for x in X),
        retained_ack=sum(x["ack_tick"] is not None for x in X),
        same_call_slot_load_after_retained_ack=slot_matches,
    )
    return rec, attempts


if __name__ == "__main__":
    names = sys.argv[1:] or list(WORK)
    keys = [(m, w) for w in names for m in MODES[2:]]
    with ProcessPoolExecutor(min(6, len(keys))) as pool:
        result = list(pool.map(profile, keys))
    for item, _ in result:
        print(item)
    if tuple(names) == WORK:
        export(HERE / "results/backup_summary.csv", [k for k, _ in result])
        export(
            HERE / "results/backup_events.csv",
            [q for _, p in result for q in p],
        )
