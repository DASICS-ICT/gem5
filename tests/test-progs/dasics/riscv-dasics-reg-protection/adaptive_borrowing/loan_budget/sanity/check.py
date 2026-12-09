"""Check per-generation accounts against actual retired instructions and prefix events."""

import configparser
import csv
import gzip
import re
import sys
from collections import (
    Counter,
    defaultdict,
)
from pathlib import Path

root = Path(sys.argv[1]).resolve()


def need(ok, why):
    if not ok:
        raise ValueError(why)


def verify(name, k):
    path = root / f"{name}-{k}"
    with (path / "budget-events.csv").open() as f:
        entries = list(csv.DictReader(f))
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(path / "m5out/config.ini")
    cpu = cfg["system.cpu"]
    need(
        [
            cpu.getint(v)
            for v in (
                "numThreads",
                "numROBEntries",
                "numPhysIntRegs",
                "numPhysFloatRegs",
                "dasicsIntLoanBudget",
                "dasicsNumBorrowCandidates",
            )
        ]
        == [1, 96, 128, 160, k, 31],
        (name, k, "CPU"),
    )
    need(
        cpu.getboolean("dasicsSaveProbe")
        and cfg[cpu["clk_domain"]].getint("clock") == 500,
        (name, k, "clock or borrowing"),
    )
    with gzip.open(path / "m5out/trace.gz", "rt") as f:
        log = f.read()
    commit = {
        int(sn): int(pc, 16)
        for sn, pc in re.findall(
            r"PRF retire tid=0 sn=(\d+) pc=(0x[\da-f]+)", log
        )
    }
    normal = {
        int(sn): int(num)
        for sn, num in re.findall(
            r"PRF rename tid=0 sn=(\d+) pc=0x[\da-f]+ arch=\d+ old=(?:-?\d+) new=(\d+)",
            log,
        )
    }
    prot = set(map(int, re.findall(r"PRF protect tid=0 sn=(\d+) arch=", log)))
    reserves = {}
    resolved = {}
    charges = Counter()
    events = Counter()
    versions = defaultdict(set)
    released = defaultdict(set)
    blocked = []
    abandoned = []
    for row in entries:
        sn = int(row["save_sn"])
        owner = int(row["owner_sn"])
        gen = int(row["generation"])
        arch = int(row["arch"])
        phys = int(row["phys"])
        charge = int(row["charged"])
        pc = int(row["pc"], 0)
        op = row["event"]
        tick = int(row["tick"])
        need(
            gen in prot and int(row["tid"]) == 0 and int(row["limit"]) == k,
            row,
        )
        events[op] += 1
        if op == "reserve":
            need(
                sn
                and sn < owner
                and owner not in [v[1] for v in reserves.values()]
                and sn not in reserves,
                row,
            )
            need(charge == charges[gen] and (k < 0 or charge < k), row)
            reserves[sn] = (gen, owner, pc, arch, phys, tick)
        elif op in ("charge", "cancel"):
            need(sn not in resolved and sn in reserves, row)
            rg, ro, rp, ra, rphy, rt = reserves[sn]
            need(
                (gen, owner, pc, arch, phys) == (rg, ro, rp, ra, rphy)
                and tick >= rt,
                row,
            )
            if op == "charge":
                charges[gen] += 1
                need(
                    sn in commit
                    and commit[sn] == pc
                    and arch not in versions[gen]
                    and int(row["slot"], 0) > 0,
                    row,
                )
                versions[gen].add(arch)
                if owner not in commit:
                    abandoned.append((gen, sn, owner))
            else:
                need(sn not in commit and owner not in commit, row)
                released[gen].add(sn)
            need(charge == charges[gen] and (k < 0 or charge <= k), row)
            resolved[sn] = op
        elif op == "blocked":
            need(sn == 0 and charge == k and charge == charges[gen], row)
            if owner in commit:
                need(
                    commit[owner] == pc
                    and owner in normal
                    and normal[owner] != phys,
                    ("blocked owner must retire with ordinary mapping", row),
                )
                blocked.append((gen, owner))
        else:
            raise ValueError(row)
    need(
        reserves.keys() == resolved.keys()
        and len({r[1] for r in reserves.values()}) == len(reserves),
        (name, k, "unresolved reservations"),
    )
    repaid = sum(
        any(
            charged[0] == gen and r < save
            for save, charged in reserves.items()
            if resolved[save] == "charge"
        )
        for gen, keys in released.items()
        for r in keys
    )
    if k == 0:
        need(not reserves and not charges, (name, k))
    return dict(
        scenario=name,
        budget=k,
        protected_generations=len(prot),
        charged_generations=len(charges),
        max_charged=max(charges.values(), default=0),
        reserves=events["reserve"],
        charges=events["charge"],
        cancelled=events["cancel"],
        charged_after_same_gen_cancel=repaid,
        blocked=events["blocked"],
        blocked_normal_commits=len(blocked),
        charged_without_retired_owner=len(abandoned),
    )


rows = [
    verify(n, k)
    for n, ks in [("mixed", [0, 1, -1]), ("rollback", [1, -1])]
    for k in ks
]
with (root / "sanity-results.csv").open("w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
for r in rows:
    print(r)
mixed = {r["budget"]: r for r in rows if r["scenario"] == "mixed"}
need(
    mixed[0]["protected_generations"] == 3
    and not mixed[0]["reserves"]
    and mixed[0]["blocked_normal_commits"] > 0,
    "K=0 failed to exercise an ordinary-only fallback",
)
need(
    mixed[1]["max_charged"] == 1
    and mixed[1]["charged_generations"] >= 2
    and mixed[1]["blocked_normal_commits"] >= 2,
    "K=1 failed to exercise per-call limits and reset",
)
need(
    mixed[1]["charged_after_same_gen_cancel"] > 0,
    "Missing repayment before a real save from the same generation",
)
need(
    mixed[-1]["max_charged"] > 1 and not mixed[-1]["blocked"],
    "Unlimited control failed to expose multiple actual holds",
)
print(
    "PASS full-size v5_full: K=0 ordinary, K=1 reset and ordinary fallbacks, squash then same-generation charge, unlimited multiple holds."
)
