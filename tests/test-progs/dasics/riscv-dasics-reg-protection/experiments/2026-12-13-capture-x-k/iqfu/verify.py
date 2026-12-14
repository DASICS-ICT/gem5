# SPDX-License-Identifier: BSD-3-Clause
"""Verify the archived chroma cohort, FU grants and head-of-line stalls."""

import csv
from collections import Counter
from itertools import (
    groupby,
    product,
)
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODES = ("C12", "C13")
TARGETS = (1229, 1240, 1243, 1244, 1256, 1257)


def rows(name):
    with (ROOT / "tables" / f"{name}.csv").open(newline="") as f:
        yield from csv.DictReader(f)


def index(name):
    entries = list(rows(name))
    data = {(r["mode"], int(r["call"]), int(r["offset"])): r for r in entries}
    assert len(data) == len(entries), name
    return data


def check_cohort(data):
    # The historical filter uses source-writeback-to-issue lags. A new
    # observation (such as the measured IQ) never selects cohort members.
    cohort = list(rows("cohort"))
    assert len(cohort) == len({r["call"] for r in cohort}) == 189
    frozen = set()
    for r in cohort:
        call = int(r["call"])
        assert int(r["owner"]) == int(r["save"]) + 1
        lags = []
        for k, mode in product((1243, 1256), MODES):
            issue = r[f"{mode}_issue_{k}"]
            assert issue == data[mode, call, k]["issue"]
            lags.append(int(issue) - int(r[f"{mode}_src_ready_{k}"]))
        if lags == [2, 23, 0, 25]:
            frozen.add(call)
    assert len(frozen) == 169 and 4 in frozen
    predicted = index("predictions")
    assert predicted.keys() == set(product(MODES, frozen, TARGETS))
    for key, r in predicted.items():
        assert all(data[key][k] == v for k, v in r.items()), key
    for call in frozen:
        assert data["C12", call, 1256]["wait"] == "0"
        new = data["C13", call, 1256]
        assert [
            int(new[k]) for k in ("wait", "hol", "hol1243", "own_busy")
        ] == [25, 20, 19, 5]
    print("169/189 historical pairs, all 2,028 six-offset forecasts matched.")


def check_witnesses(data):
    counts, heads = Counter(), Counter()
    seen = set()
    for r in rows("witness1256"):
        key = (r["mode"], int(r["call"]), int(r["offset"]))
        t = data[key]
        c = int(r["cycle"])
        assert key[-1] == 1256 and (key, c) not in seen
        seen.add((key, c))
        assert (r["sn"], r["iq"]) == (t["sn"], t["iq"])
        assert int(t["ready"]) <= c < int(t["issue"])
        assert r["head_live"] == "1" and int(r["head_sn"]) < int(r["sn"])
        assert (
            r["tag"] == "behind"
            and int(r["rank"]) > 0
            and r["reason"] == "hol"
        )
        assert r["head_iq"] != r["iq"] and "-" not in r["head_slots"]
        assert int(r["own_free"]) & int(r["end_free"])
        assert (
            int(r["issued_before"])
            <= int(r["total_issued"])
            < int(r["width"])
            == 16
        )
        counts[key] += 1
        heads[key] += int(r["head"] == "1243")
    for mode, n, cycles in (("C12", 5, 114), ("C13", 182, 3640)):
        totals = []
        for call in range(1, 257):
            key = (mode, call, 1256)
            assert counts[key] == int(data[key]["hol"])
            assert heads[key] == int(data[key]["hol1243"])
            totals.append(counts[key])
        assert sum(totals) == cycles and sum(x > 0 for x in totals) == n
        print(f"{mode}: {n}/256 calls, {cycles} strict stalls at offset 1256.")


def check_four(data):
    # Join the raw pre-/post-arbitration snapshots to their actual owners.
    fourth = index("call4")
    slots = index("allocations4")
    for mode, k in product(MODES, TARGETS):
        key = (mode, 4, k)
        assert data[key] == fourth[key]
        assert all(data[key][field] == v for field, v in slots[key].items())
    waiting = {}
    for r in rows("arbitration4"):
        if int(r["offset"]) == 1256:
            waiting[r["mode"], int(r["cycle"])] = r
    assert set(waiting) == set(product(("C13",), range(918, 943)))
    active = {}
    live_fields = (
        "ready",
        "in_iq",
        "issued",
        "squashed",
        "redirect",
        "save_wait",
    )
    checked = set()
    grants = set()
    for k, lines in groupby(
        rows("observed4"), lambda r: (r["mode"], int(r["cycle"]))
    ):
        m, c = k
        assert k not in checked
        checked.add(k)
        frame = list(lines)
        assert sum(e["event"] == "begin" for e in frame) == 1
        (end,) = (e for e in frame if e["event"] == "end")
        by_sn = {data[m, 4, n]["sn"]: n for n in TARGETS}
        blocked = {}
        for e in frame:
            assert e["call"] == "4"
            tag, sn = e["event"], e["sn"]
            slot = (m, e["iq"], e["fu"])
            if tag == "free":
                if owner := active.pop(slot, None):
                    assert c == int(owner["free"])
            if sn in by_sn:
                key = m, 4, by_sn[sn]
                t = data[key]
                assert e["iq"] == t["iq"] and e["pc"] == t["pc"]
                if tag in ("dispatch", "ready", "grant"):
                    assert c == int(t["issue" if tag == "grant" else tag])
                if tag == "grant":
                    assert e["fu"] == t["fu"] and slot not in active
                    active[slot] = t
                    grants.add(key)
            if tag == "blocked":
                blocked[sn] = e
            if sn != data[m, 4, 1256]["sn"] or tag not in (
                "behind",
                "blocked",
            ):
                continue
            w = waiting[k]
            head = blocked[e["head"]]
            assert head["sn"] == w["head_sn"] and head["free_mask"] == "0"
            assert head["fu"] == "-1" and head["op"] == e["op"] == "IntAlu"
            assert tag == w["tag"]
            for item in (head, e):
                assert tuple(int(item[name]) for name in live_fields) == (
                    1,
                    1,
                    0,
                    0,
                    0,
                    0,
                )
            assert w["total_issued"] == end["issued_before"]
            assert e["free_mask"] == w["own_free"]
            assert end["iq1"] == w["end_free"]
            if c < 938:
                assert tag == "behind" and e["iq"] == "1" and head["iq"] == "0"
                assert w["own_free"] == w["end_free"] == "3"
                assert int(w["total_issued"]) <= 2
                assert w["head"] == ("1235" if c == 935 else "1243")
            else:
                assert tag == "blocked" and w["own_free"] == "0"
            for u, n in enumerate(w["head_slots"].split()):
                owner = slots[m, 4, int(n)]
                assert owner["iq"] == head["iq"] and int(owner["fu"]) == u
                assert int(owner["issue"]) <= c < int(owner["free"])
            del waiting[k]
    assert not waiting and not active
    assert checked == set(product(MODES, range(832, 1021)))
    assert grants == set(product(MODES, (4,), TARGETS))
    print("Call 4: C12 no wait; C13 20 strict stalls and 5 local FU stalls.")


def main():
    if not __debug__:
        raise RuntimeError("Run without -O to enable assertions")
    data = index("targets")
    assert data.keys() == set(product(MODES, range(1, 257), TARGETS))
    for r in data.values():
        duration = int(r["free"]) - int(r["issue"])
        assert duration == (20 if r["opclass"] == "IntDiv" else 1)
        assert int(r["issue"]) - int(r["ready"]) == int(r["wait"])
        assert int(r["wait"]) == sum(
            int(r[f])
            for f in (
                "hol",
                "own_busy",
                "behind_busy",
                "pool_used_later",
                "other",
            )
        )
    check_cohort(data)
    check_witnesses(data)
    check_four(data)


if __name__ == "__main__":
    main()
