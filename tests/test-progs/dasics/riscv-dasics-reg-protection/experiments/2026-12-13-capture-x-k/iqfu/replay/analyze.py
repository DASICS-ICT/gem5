# SPDX-License-Identifier: BSD-3-Clause
"""Read-only analysis of the actual age heap, FU state and grants.

Times are CPU cycles from the body marker retirement. The path and event
streams share a hardware thread and are joined by dynamic sequence number.
"""

import csv
import sys
from collections import (
    Counter,
    defaultdict,
)
from concurrent.futures import ProcessPoolExecutor
from itertools import groupby
from pathlib import Path

ROOT = Path(__file__).resolve().parent
KEYS = {159, 184, 189, 193, 306, 307, 310, 338, 351, 392, 1187, 1862, 1883}
KEYS.update(range(1227, 1259))
KEYS.update(range(1294, 1299))
KEYS.update([1308, 1319])
PERIOD = 500
LIVE = ["1", "1", "0", "0", "0", "0"]


def read(path):
    with path.open(newline="") as fp:
        yield from csv.DictReader(fp)


def store(dst, data):
    assert data
    with dst.open("x", newline="") as fp:
        w = csv.DictWriter(fp, fieldnames=data[0], lineterminator="\n")
        w.writeheader()
        w.writerows(data)


def guest(root):
    marks = defaultdict(list)
    for r in read(root / "m5out/committed.csv"):
        if r["kind"] == "marker":
            marks[r["label"]].append((int(r["sn"]), int(r["tick"]) // PERIOD))
    assert len(marks["body"]) == len(marks["return_gate"]) == 256
    wb = {}
    for row in csv.reader((root / "m5out/timeline.csv").open()):
        if row[1] == "W":
            wb[int(row[2])] = int(row[0]) // PERIOD
    j = 0
    p = None
    for r in read(root / "m5out/path.csv"):
        if r["kind"] not in ("G", "B"):
            continue
        sn = int(r["sn"])
        if p is None:
            if j == 256 or sn != marks["body"][j][0]:
                continue
            p = {}
            zero = marks["body"][j][1]
            ordinal = int(r["ordinal"])
        if sn == marks["return_gate"][j][0]:
            assert len(p) == 1884
            j += 1
            yield j, zero, p
            p = None
            continue
        offset = len(p)
        assert int(r["ordinal"]) - ordinal == offset
        assert int(r["pc"], 16) in range(0xB7430, 0xB76E8)
        p[sn] = dict(
            offset=offset,
            pc=r["pc"],
            op=r["op"],
            sn=sn,
            src=r["src"].strip(),
            dst=r["dst"].strip(),
            rename=int(r["rename"]) // PERIOD - zero,
            issue=int(r["issue"]) // PERIOD - zero,
            wb=wb[sn] - zero if sn in wb else "",
            retire=int(r["tick"]) // PERIOD - zero,
        )
    assert j == 256


def scan(mode):
    root = ROOT / "primary" / mode / "chroma"
    out, detail, alloc, wit, by_call = [], [], [], [], []
    with (root / "xk.csv.iqfu").open() as raw:
        stream = csv.reader(raw)
        fields = next(stream)
        assert (
            fields[2] == "event" and fields[-1] == "iq3" and len(fields) == 23
        )
        for (j, zero, p), (call, lines) in zip(
            guest(root), groupby(stream, lambda r: r[1]), strict=True
        ):
            assert j == int(call)

            def ix(num):
                return p[num]["offset"] if num in p else -1

            life = defaultdict(dict)
            wait = defaultdict(list)
            place = {}
            active = {}
            poolmap = {}
            release = {}
            audit = Counter()
            for tick, events in groupby(lines, lambda r: r[0]):
                rawtick = int(tick)
                assert rawtick % PERIOD == 0
                t = rawtick // PERIOD - zero
                head = {}
                winners = set()
                cycle = []
                used = -1
                done = -1
                states = None
                for z in events:
                    tag = z[2]
                    if tag == "free":
                        q, f = int(z[6]), int(z[7])
                        assert int(z[19 + q]) & (1 << f)
                        prev = active.pop((q, f), None)
                        if prev is not None:
                            release[prev] = t
                        continue
                    if tag == "begin":
                        assert used == -1
                        used = 0
                        continue
                    if tag == "end":
                        done = int(z[10])
                        assert used >= 0 and done <= int(z[11]) == 16
                        states = tuple(map(int, z[19:23]))
                        continue
                    sn = int(z[3])
                    offset = ix(sn)
                    q = int(z[6])
                    if tag in ("dispatch", "ready", "grant") and offset >= 0:
                        assert int(z[4], 16) == int(p[sn]["pc"], 16)
                        assert 0 <= q < 4 and tag not in life[sn], (
                            mode,
                            j,
                            sn,
                            t,
                            z,
                        )
                        life[sn][tag] = t
                        if tag == "dispatch":
                            place[sn] = q
                            occupancy = list(map(int, z[19:23]))
                            assert q == next(
                                k for k, u in enumerate(occupancy) if u < 18
                            )
                            life[sn]["pre"] = " ".join(z[19:23])
                            life[sn]["class"] = z[5]
                        else:
                            assert place[sn] == q
                    if tag == "grant":
                        f = int(z[7])
                        assert 0 <= q < 4 and 0 <= f < 2 and sn not in winners
                        assert (q, f) not in active, (
                            mode,
                            j,
                            t,
                            q,
                            f,
                            sn,
                            active,
                        )
                        assert not (int(z[18]) & (1 << f))
                        assert (
                            used >= 0 and done < 0 and int(z[10]) < int(z[11])
                        )
                        # The bracket also covers speculative caller grants.
                        # They occupy units even across a pending redirect.
                        if offset >= 0:
                            assert z[12:18] == LIVE, (mode, j, t, z)
                        active[q, f] = sn
                        poolmap[sn] = (q, f)
                        winners.add(sn)
                        if offset >= 0:
                            assert t == p[sn]["issue"], (mode, j, sn, t, p[sn])
                            assert "ready" in life[sn]
                            audit["grants"] += 1
                        continue
                    if tag not in ("blocked", "behind"):
                        continue
                    assert used >= 0 and done < 0 and int(z[10]) < int(z[11])
                    hs = int(z[8])
                    if tag == "blocked":
                        assert hs == sn and z[7] == "-1" and z[18] == "0"
                        assert z[5] not in head
                        head[z[5]] = z
                    else:
                        assert (
                            hs == int(head[z[5]][3])
                            and sn > hs
                            and int(z[9]) > 0
                        )
                    if offset not in KEYS:
                        continue
                    older = head[z[5]]
                    hq = int(older[6])
                    assert z[12:18] == LIVE and place[sn] == q, (mode, j, t, z)
                    assert int(z[18]) == int(z[19 + q])
                    assert int(z[19 + hq]) == 0

                    def units(qid):
                        return " ".join(
                            (
                                str(ix(active.get((qid, f))))
                                if (qid, f) in active
                                else "-"
                            )
                            for f in range(2)
                        )

                    cycle.append(
                        dict(
                            mode=mode,
                            call=j,
                            cycle=t,
                            offset=offset,
                            sn=sn,
                            opclass=z[5],
                            iq=q,
                            tag=tag,
                            rank=int(z[9]),
                            head=ix(hs),
                            head_sn=hs,
                            head_iq=hq,
                            head_live=int(older[12:18] == LIVE),
                            head_slots=units(hq),
                            own_slots=units(q),
                            own_free=int(z[18]),
                            issued_before=int(z[10]),
                            width=int(z[11]),
                            tick=rawtick,
                        )
                    )
                if not cycle:
                    continue
                assert done >= 0
                for e in cycle:
                    assert (
                        e["sn"] not in winners and e["head_sn"] not in winners
                    )
                    q = e["iq"]
                    e["total_issued"] = done
                    e["end_free"] = states[q]
                    if e["tag"] == "blocked":
                        reason = "own_busy"
                    elif not e["own_free"]:
                        reason = "behind_busy"
                    elif not e["head_live"] or done >= e["width"]:
                        reason = "other"
                    elif not (e["own_free"] & e["end_free"]):
                        reason = "pool_used_later"
                    else:
                        # An older head actually failed. The younger op
                        # also retained an idle compatible FU through the
                        # end of this cycle, with issue bandwidth left over.
                        assert e["head_iq"] != q and e["rank"] > 0
                        reason = "hol"
                    e["reason"] = reason
                    wait[e["sn"]].append(e)
                    if j == 4 and e["offset"] in (
                        338,
                        1243,
                        1244,
                        1256,
                        1257,
                        1296,
                        1298,
                    ):
                        detail.append(e)
                    if e["offset"] == 1256 and reason == "hol":
                        wit.append(e)
            assert audit["grants"] == 1478, (mode, j, audit)
            for sn, rec in p.items():
                off = rec["offset"]
                if off not in KEYS:
                    continue
                obs = life[sn]
                q, f = poolmap[sn]
                assert "grant" in obs and "ready" in obs and "dispatch" in obs
                assert (
                    rec["rename"]
                    <= obs["dispatch"]
                    <= obs["ready"]
                    <= rec["issue"]
                    <= rec["retire"]
                )
                delta = rec["issue"] - obs["ready"]
                assert sn in release
                duration = release[sn] - rec["issue"]
                assert duration == (20 if obs["class"] == "IntDiv" else 1), (
                    mode,
                    j,
                    off,
                    obs,
                    duration,
                )
                events = wait[sn]
                assert [e["cycle"] for e in events] == list(
                    range(obs["ready"], rec["issue"])
                ), (mode, j, off, obs, rec, events[:2])
                reasons = Counter(e["reason"] for e in events)
                target = dict(
                    mode=mode,
                    call=j,
                    **rec,
                    dispatch=obs["dispatch"],
                    ready=obs["ready"],
                    iq=q,
                    fu=f,
                    free=release[sn],
                    opclass=obs["class"],
                    wait=delta,
                    hol=reasons["hol"],
                    hol1243=sum(
                        e["reason"] == "hol" and e["head"] == 1243
                        for e in events
                    ),
                    own_busy=reasons["own_busy"],
                    behind_busy=reasons["behind_busy"],
                    pool_used_later=reasons["pool_used_later"],
                    other=reasons["other"],
                    occupancy_before_dispatch=obs["pre"],
                )
                out.append(target)
                if off == 1256:
                    by_call.append(target)
            if j == 4:
                for sn, r in p.items():
                    if (
                        sn in poolmap
                        and sn in release
                        and r["issue"] <= 1019
                        and release[sn] >= 886
                    ):
                        q, f = poolmap[sn]
                        alloc.append(
                            dict(
                                mode=mode,
                                call=j,
                                **r,
                                iq=q,
                                fu=f,
                                ready=life[sn]["ready"],
                                free=release[sn],
                            )
                        )
            if j % 64 == 0:
                print(mode, "checked", j, "calls", flush=True)
    assert len(by_call) == 256
    print(mode, "#1256 strict HOL counts", Counter(r["hol"] for r in by_call))
    return out, detail, alloc, wit


def main():
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    dest = ROOT / (sys.argv[1] if len(sys.argv) > 1 else "results")
    assert not dest.exists()
    with ProcessPoolExecutor(2) as workers:
        pairs = list(workers.map(scan, ("C12", "C13")))
    dest.mkdir()
    for i, name in enumerate(
        ("targets", "arbitration4", "allocations4", "witness1256")
    ):
        store(dest / (name + ".csv"), pairs[0][i] + pairs[1][i])
    targets = pairs[0][0] + pairs[1][0]
    store(dest / "call4.csv", [r for r in targets if r["call"] == 4])
    for r in targets:
        if r["call"] == 4 and r["offset"] in (
            1229,
            1240,
            1243,
            1244,
            1256,
            1257,
            1296,
            1298,
            1308,
            1319,
        ):
            print(
                *(
                    r[k]
                    for k in "mode offset pc iq fu ready issue wb free wait hol hol1243 own_busy behind_busy".split()
                )
            )
    print("Profiles verified", len(targets), "target records in 512 calls.")
    print("All 512 x 1478 retired integer grants match firstIssue.")


if __name__ == "__main__":
    main()
