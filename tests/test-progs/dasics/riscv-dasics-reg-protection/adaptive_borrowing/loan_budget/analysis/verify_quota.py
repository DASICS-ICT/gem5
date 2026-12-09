# SPDX-License-Identifier: BSD-3-Clause
"""Reconcile integer loan reservations, cancellations and charges with retired SAVEs."""

import csv
from collections import Counter
from pathlib import Path


def need(test, detail):
    if not test:
        raise ValueError(detail)


def n(row, field):
    return int(row[field], 0)


def rows(path, fields):
    with path.open(newline="") as stream:
        reader = csv.DictReader(stream)
        need(
            set(fields.split()) <= set(reader.fieldnames or ()),
            f"{path}: incomplete header",
        )
        yield from reader


def verify_rows(mode, limit, software, provenance, admissions):
    """Return global event counts and one row per committed integer protection generation."""
    need(limit >= -1, f"Invalid limit {limit}")
    groups, saved, regs, active = {}, {}, set(), {}
    for r in provenance:
        k = r["event"]
        if k not in ("protect", "leave", "save"):
            continue
        tid, gen, sn, tick = (
            n(r, f) for f in ("tid", "generation", "sn", "tick")
        )
        key = (tid, gen)
        call, func = n(r, "call"), r["function"]
        need(
            call > 0 and func in ("setup", "chroma"),
            f"{mode}: unattributed {r}",
        )
        if k == "protect":
            need(
                tid not in active
                and key not in groups
                and gen == sn
                and gen > 0,
                f"{mode}: overlapping or repeated protection generation",
            )
            active[tid] = key
            groups[key] = dict(
                mode=mode,
                tid=tid,
                generation=gen,
                function=func,
                call_from_start=call,
                phase=r["phase"],
                protect_tick=tick,
                leave_sn=0,
                reserve=0,
                cancel=0,
                charge=0,
                blocked=0,
                peak_reserved_plus_charged=0,
                limit=limit,
            )
            continue
        need(
            active.get(tid) == key,
            f"{mode}: {k} for an inactive generation {key}",
        )
        group = groups[key]
        need(
            (func, call) == (group["function"], group["call_from_start"]),
            f"{mode}: protect, save or leave disagree on call identity",
        )
        if k == "leave":
            need(
                sn > gen and tick >= group["protect_tick"],
                f"{mode}: LEAVE order",
            )
            group["leave_sn"] = sn
            del active[tid]
            continue
        idx = tid, sn
        arch, slot = n(r, "arch"), n(r, "slot")
        need(
            r["bank"] == "G"
            and n(r, "origin_sn") == sn
            and sn > gen
            and 0 < arch <= 31
            and slot > 0
            and not slot % 8,
            f"{mode}: invalid SAVE {r}",
        )
        need(
            idx not in saved and (key, arch) not in regs,
            f"{mode}: duplicate saved version {r}",
        )
        regs.add((key, arch))
        saved[idx] = (
            tick,
            key,
            n(r, "pc"),
            arch,
            n(r, "phys"),
            n(r, "owner"),
            slot,
        )
    need(
        not active and bool(groups) == (not software),
        f"{mode}: unclosed or absent generation",
    )

    counts, pending, final, charged_sns = Counter(), {}, set(), set()
    previous_tick = -1
    for r in admissions:
        k, tick = r["event"], n(r, "tick")
        need(
            k in ("reserve", "cancel", "charge", "blocked")
            and tick >= previous_tick,
            f"{mode}: invalid budget event or timestamp {r}",
        )
        previous_tick = tick
        tid, gen, sn, owner, pc, arch, phys, slot = (
            n(r, f)
            for f in (
                "tid",
                "generation",
                "save_sn",
                "owner_sn",
                "pc",
                "arch",
                "phys",
                "slot",
            )
        )
        key, idx = (tid, gen), (tid, sn)
        need(
            key in groups and n(r, "limit") == limit,
            f"{mode}: unknown generation/budget {r}",
        )
        group = groups[key]
        count = group["charge"]
        need(
            tick >= group["protect_tick"]
            and owner > gen
            and 0 < arch <= 31
            and pc > 0,
            f"{mode}: invalid admission identity {r}",
        )
        need(
            n(r, "charged") == count + int(k == "charge"),
            f"{mode}: inconsistent occupancy {count} vs {r}",
        )
        if k == "blocked":
            reserved_here = int(tid in pending and pending[tid][0] == key)
            need(
                limit >= 0
                and count + reserved_here >= limit
                and group["blocked"] == 0
                and sn == slot == 0,
                f"{mode}: apparently eligible request blocked before reaching cap {r}",
            )
        elif k == "reserve":
            need(
                slot == 0
                and tid not in pending
                and idx not in final
                and 0 < sn < owner,
                f"{mode}: overlapping or invalid reservation {r}",
            )
            need(
                limit < 0 or count < limit, f"{mode}: reserved beyond cap {r}"
            )
            pending[tid] = (key, sn, pc, arch, phys, owner, tick)
            group["peak_reserved_plus_charged"] = max(
                group["peak_reserved_plus_charged"], count + 1
            )
        else:
            prev = pending.pop(tid, None)
            need(
                prev
                and prev[:6] == (key, sn, pc, arch, phys, owner)
                and idx not in final,
                f"{mode}: missing/repeated/different reservation for {r}",
            )
            final.add(idx)
            if k == "cancel":
                need(
                    slot == 0 and idx not in saved,
                    f"{mode}: canceled SAVE retired {r}",
                )
            else:
                need(idx in saved, f"{mode}: charged SAVE never retired {r}")
                ct, *fields = saved[idx]
                need(
                    prev[-1] <= ct <= tick
                    and fields == [key, pc, arch, phys, owner, slot],
                    f"{mode}: retirement/charge identity or time mismatch {r}, {saved[idx]}",
                )
                charged_sns.add(idx)
        group[k] += 1
        counts[k] += 1
    need(
        not pending and charged_sns == set(saved),
        f"{mode}: orphan reservations or committed SAVE without matching charge",
    )
    need(
        counts["reserve"] == counts["charge"] + counts["cancel"],
        f"{mode}: quota conservation",
    )
    if software or limit == 0:
        need(
            not counts["charge"],
            f"{mode}: borrowed without allocation permission",
        )
    if limit < 0:
        need(
            not counts["blocked"],
            f"{mode}: unlimited budget blocked a candidate",
        )
    totals = {k: counts[k] for k in ("reserve", "cancel", "charge", "blocked")}
    totals.update(
        mode=mode,
        limit=limit,
        generations=len(groups),
        generations_with_block=sum(g["blocked"] > 0 for g in groups.values()),
    )
    return totals, list(groups.values())


def verify_case(case: Path, limit: int, *, software: bool = False):
    case = Path(case)
    prov = rows(
        case / "m5out/provenance.csv",
        "tick event tid generation function call phase sn pc bank arch phys slot origin_sn owner",
    )
    admissions = rows(
        case / "budget-events.csv",
        "tick event tid generation save_sn owner_sn pc arch phys charged limit slot",
    )
    return verify_rows(case.name, limit, software, prov, admissions)


def selftest():
    def text(fields):
        return {k: str(v) for k, v in fields.items()}

    def m(t, k, s, owner, charged, slot=0):
        return text(
            dict(
                tick=t,
                event=k,
                tid=0,
                generation=4,
                pc=40,
                arch=8,
                phys=54,
                save_sn=s,
                owner_sn=owner,
                charged=charged,
                limit=1,
                slot=slot,
            )
        )

    def p(t, k, s):
        return text(
            dict(
                tick=t,
                event=k,
                tid=0,
                generation=4,
                function="setup",
                call=1,
                phase="roi",
                sn=s,
                pc=40,
                bank="G",
                arch=8,
                phys=54,
                slot=0x8000,
                origin_sn=s,
                owner=16,
            )
        )

    prov = [p(10, "protect", 4), p(35, "save", 15), p(60, "leave", 20)]
    evs = [
        m(15, "reserve", 11, 12, 0),
        m(20, "cancel", 11, 12, 0),
        m(30, "reserve", 15, 16, 0),
        m(40, "charge", 15, 16, 1, 0x8000),
        m(45, "blocked", 0, 24, 1),
    ]
    counts, _ = verify_rows("test", 1, False, prov, evs)
    need(
        counts["charge"] == counts["cancel"] == counts["blocked"] == 1,
        "valid-case selftest",
    )
    for bad in (
        evs[:3] + evs[4:],
        evs + [m(50, "reserve", 23, 24, 1)],
        evs[:3] + [m(40, "charge", 15, 16, 1, 0x8010)],
        [evs[0], evs[1], evs[1]],
    ):
        try:
            verify_rows("test", 1, False, prov, bad)
        except ValueError:
            continue
        raise AssertionError("Quota corruption was accepted")


if __name__ == "__main__":
    selftest()
    print(
        "PASS cancellation, reservation capacity and charge provenance checks"
    )
