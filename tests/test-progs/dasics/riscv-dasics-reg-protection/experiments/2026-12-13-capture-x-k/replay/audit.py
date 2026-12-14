# SPDX-License-Identifier: BSD-3-Clause
"""Independently reconstruct reservations, handoffs and IQ permissions."""

import csv
import json
import sys
from collections import (
    Counter,
    defaultdict,
)
from pathlib import Path


def audit(path):
    counts = Counter()
    waits, denied, ordinary = set(), set(), set()
    ledger, charges, ids = defaultdict(set), defaultdict(set), {}
    outstanding = defaultdict(set)
    events = defaultdict(dict)
    uniform = defaultdict(set)
    concurrent = Counter()
    with (path / "xk.csv").open() as stream:
        cfg = dict(pair.split("=") for pair in stream.readline().split()[1:])
        limit = 999 if cfg["k"] == "unlimited" else int(cfg["k"])
        cap = cfg["release"] == "capture"
        for i, row in enumerate(csv.DictReader(stream)):
            e, bank = row["event"], row["bank"]
            tid, gen, sn, owner, tick, aux = (
                int(row[k])
                for k in ("tid", "gen", "save", "owner", "tick", "aux")
            )
            assert tid == 0 and cfg["enabled"] == "1", (path, i)
            counts[e] += 1
            if bank != "-":
                assert gen and bank in ("G", "F")
                key = (tid, bank, gen)
                r, c = ledger[key], charges[key]
                quota = limit if bank == "G" else 999
                counts[bank + "_" + e] += 1
                if e in ("try", "deny"):
                    assert (e == "deny") == (len(r) + len(c) >= quota)
                    assert (aux & 255) == (int(cfg["x"]) if bank == "G" else 0)
                    uniform[bank].add(aux)
                    if e == "deny":
                        denied.add(owner)
                if e == "wait":
                    assert (
                        owner not in waits and cfg["x"] == "1" and bank == "G"
                    )
                    waits.add(owner)
                if e == "reserve":
                    assert sn not in ids and sn and owner == sn + 1
                    if cfg["x"] == "1" and bank == "G":
                        assert owner in waits
                    ids[sn] = (key, owner, row["arch"], row["phys"])
                    r.add(sn)
                    concurrent[tick, bank] += 1
                    counts["peak_active_" + bank] = max(
                        counts["peak_active_" + bank], aux
                    )
                if e in ("charge", "refund", "keep", "orphan", "drain"):
                    old, oid, arch, phys = ids[sn]
                    assert old == key and (not owner or owner == oid)
                    assert (arch, phys) == (row["arch"], row["phys"])
                if e in ("charge", "refund"):
                    assert sn in r and sn not in c
                    r.remove(sn)
                    if e == "charge":
                        c.add(sn)
                if e in ("keep", "drain"):
                    assert sn in c
                assert len(r) + len(c) <= quota
                assert (len(r), len(c)) == (int(row["r"]), int(row["c"]))
                counts["peak_budget_" + bank] = max(
                    counts["peak_budget_" + bank], len(r) + len(c)
                )
                counts["peak_charged_" + bank] = max(
                    counts["peak_charged_" + bank], len(c)
                )
            if e in ("ordinary", "wait_squash"):
                assert owner in waits and owner not in ordinary
                ordinary.add(owner)
            if not sn or e in ("load", "forward"):
                continue
            ev = events[sn]
            assert sn in ids, (path, e, sn)
            key, oid, arch, phys = ids[sn]
            if e not in (
                "reserve",
                "charge",
                "refund",
                "keep",
                "orphan",
                "drain",
            ):
                counts[key[1] + "_" + e] += 1
            if e in (
                "ready",
                "permit",
                "issue",
                "wb",
                "owner_commit",
                "retire",
            ):
                assert owner == oid
                assert "charge" in ev
            if e == "ready":
                assert aux == int(not cap)
                assert tick == (ev["charge"] if cap else ev["retire"] + 500)
            if e == "permit":
                assert tick >= ev["ready"]
            if e == "issue":
                assert tick >= ev["permit"]
            if e == "wb":
                assert tick >= ev["issue"]
            if e == "owner_commit":
                assert "retire" in ev and "wb" in ev
            if e in ("send", "retain"):
                assert "charge" in ev
            assert e not in ev, (path, sn, e)
            ev[e] = tick
    for key, r in ledger.items():
        assert not r, (path, key, r)
    for sn, ev in events.items():
        bank = ids[sn][0][1]
        assert ("charge" in ev) != ("refund" in ev)
        if "refund" in ev:
            assert not ev.keys() & {
                "permit",
                "issue",
                "retire",
                "send",
                "keep",
            }
        if "charge" in ev:
            assert ("retire" in ev) != ("keep" in ev), (path, sn, ev)
        if "retire" in ev and "issue" in ev:
            counts[bank + "_issued_early"] += int(ev["issue"] < ev["retire"])
            counts[bank + "_wb_early"] += int(
                ev.get("wb", ev["retire"]) < ev["retire"]
            )
            if not cap:
                assert ev["issue"] >= ev["retire"] + 500
        if "orphan" in ev:
            assert "owner_commit" not in ev
    counts["peak_same_tick_G"] = max(
        [v for (t, b), v in concurrent.items() if b == "G"] or [0]
    )
    counts["blocked_owners"] = len(denied)
    counts["g_generations"] = sum(k[1] == "G" for k, v in charges.items() if v)
    counts["g_at_least_3"] = sum(
        k[1] == "G" and len(v) >= 3 for k, v in charges.items()
    )
    assert counts["charge"] == counts["retire"] + counts["keep"]
    assert counts["reserve"] == counts["charge"] + counts["refund"]
    return counts


if __name__ == "__main__":
    for d in sys.argv[1:]:
        print(d, dict(audit(Path(d))))
