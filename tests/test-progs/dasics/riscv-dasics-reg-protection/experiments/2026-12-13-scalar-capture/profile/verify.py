# SPDX-License-Identifier: BSD-3-Clause
"""Check the retired s0 profiles and recover the original chroma cohort."""

import csv
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def read(name, count):
    with (ROOT / f"{name}.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == count, name
    return rows


def check_owners():
    owners = read("owners", 736)
    attempts = read("attempts", 877)
    retired = {
        (r["workload"], r["mode"], r["save_sn"])
        for r in attempts
        if r["retired"] == "1"
    }
    assert retired == {
        (r["workload"], r["mode"], r["save_sn"]) for r in owners
    }
    by_mode = {
        mode: {
            (r["workload"], r["ordinal"]): r
            for r in owners
            if r["mode"] == mode
        }
        for mode in ("retire", "capture")
    }
    old, new = by_mode["retire"], by_mode["capture"]
    assert len(old) == 371 and len(new) == 365
    assert all(int(r["early_wb"]) == 0 for r in old.values())
    for r in read("summary", 16):
        group = [
            x
            for x in by_mode[r["mode"]].values()
            if x["workload"] == r["workload"]
        ]
        assert len(group) == int(r["s0_saves"])
        for key in (
            "enqueued",
            "usable",
            "early_wb",
            "direct_wb",
            "indirect_wb",
        ):
            assert sum(int(x[key]) for x in group) == int(r[key])
    for key, total in (("enqueued", 27897), ("usable", 27447)):
        assert sum(int(r[key]) for r in new.values()) == total

    early = Counter()
    writers = read("early_writers", 1119)
    assert len({(r["workload"], r["ordinal"]) for r in writers}) == 1119
    for r in writers:
        assert int(r["new_wb_from_save"]) < 0 < int(r["old_wb_from_save"])
        assert int(r["wb_lead_from_gate"]) > 0
        assert int(r["wb_lead_from_rename"]) > 0
        early[r["workload"], r["owner_ordinal"]] += 1
    assert len(early) == 280
    assert sum(int(r["depth"]) == 1 for r in writers) == 520
    matched = read("matched", 365)
    assert {(r["workload"], r["ordinal"]) for r in matched} == new.keys()
    for key, row in new.items():
        for field in ("call", "digest", "pc", "op"):
            assert old[key][field] == row[field]
        assert int(row["owner_wb"]) < int(row["save_retire"])
        assert int(row["early_wb"]) == early[key]
    print("365 paired s0 owners, 280 early windows, 520 direct + 599 indirect")


def check_windows():
    windows = read("windows", 521)
    overview = {r["workload"]: r for r in read("overview", 8)}
    for p in read("performance", 8):
        r = overview[p["workload"]]
        calls = [w for w in windows if w["workload"] == r["workload"]]
        assert len(calls) == int(r["calls"])
        for side, mode in (("old", "retire"), ("new", "capture")):
            gate = sum(int(w[side]) for w in calls)
            assert gate == int(p[f"{mode}_window_cycles"])
            outside = int(p[f"{mode}_outside_windows_cycles"])
            assert gate + outside == int(r[f"{mode}_roi"])
        assert sum(int(w["saved"]) for w in calls) == int(r["gate_saved"])
        delta = int(r["retire_roi"]) - int(r["capture_roi"])
        assert delta == int(r["roi_saved"])
        assert delta == int(r["gate_saved"]) + int(r["outside_saved"])

    chroma = {
        w["call"]: w["saved"] for w in windows if w["workload"] == "chroma"
    }
    targets = set()
    adds = read("chroma_add", 254)
    assert set(chroma) - {r["call"] for r in adds} == {"1", "3"}
    for r in adds:
        assert r["pc"] == "0xb754e" and r["op"] == "c_add"
        assert r["gate_saved"] == chroma[r["call"]]
        assert r["retire_saved_arch"] == r["capture_saved_arch"]
        if r["capture_saved_arch"] == "18":
            targets.add(r["call"])
            for mode in ("retire", "capture"):
                # Both offsets are relative to the same s0 SAVE retirement.
                issue = int(r[f"{mode}_issue_minus_S"])
                assert issue == 1 + int(r[f"{mode}_other_save_minus_S"])
        else:
            assert r["capture_saved_arch"] == ""
    assert len(targets) == 228
    slow = {k for k, saved in chroma.items() if saved == "-34"}
    assert len(slow) == 168 and slow <= targets
    anchors = read("chroma_34", 1512)
    assert Counter(r["call"] for r in anchors) == dict.fromkeys(slow, 9)
    print("521 paired calls, 228 s2 targets, 168 calls slower by 34 cycles")


if __name__ == "__main__":
    check_owners()
    check_windows()
