# SPDX-License-Identifier: BSD-3-Clause
"""Pair the retired guest borrowers with the same instructions using the ordinary list."""

import csv
import json
import os
import statistics
from collections import Counter
from pathlib import Path

BATCH = Path(__file__).resolve().parent
BEFORE = Path(os.environ["DASICS_REAL_BATCH"]).resolve() / "bzip-main-sort"


def require(cond, message):
    if not cond:
        raise ValueError(message)


def records(path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream)


def number(s):
    return int(s, 0)


def tick(s):
    """Accept the sentinel of a slot that never received an ordinary free register."""
    n = number(s) if s not in ("", "NA") else -1
    return None if n in (-1, 0, 2**64 - 1) else n


def cycles(t0, t1, period):
    delta, rem = divmod(t1 - t0, period)
    require(rem == 0, f"Non-integral cycle interval {t0}..{t1}")
    return delta


def write_csv(name, rows):
    require(rows, f"no output rows for {name}")
    with (BATCH / name).open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def opened(case, mode, name):
    return records(BATCH / case / mode / "timing" / name)


def stage(rec):
    return {k: number(v) for k, v in rec.items() if v != ""}


def ref_for(case):
    return BEFORE if case == "program" else BEFORE / "dryer"


def read_armed(case, mode):
    ref = ref_for(case) / "runs" / mode
    # The case driver separately compares outputs and exact marker ticks.
    summary = json.loads((ref / "raw-summary.json").read_text())
    old_anchor = summary["stats"]["sort_gate"]
    rerun = json.loads((BATCH / case / mode / "raw-summary.json").read_text())
    require(
        rerun["stats"]["sort_gate"] == old_anchor,
        f"{case}/{mode}: gate entry moved",
    )
    return old_anchor


def summarize(case):
    ref = ref_for(case)
    old = list(records(ref / "retired-borrowers.csv"))
    wanted = {number(r["owner_sn"]): r for r in old}
    total = len(wanted)
    require(
        total > 0 and total == len(old),
        "missing or duplicate reference borrowers",
    )
    metas = {m: next(opened(case, m, "meta.csv")) for m in ("off", "on")}
    for field in ("guest_count", "guest_pc_digest", "ticks_per_clock"):
        require(
            metas["off"][field] == metas["on"][field],
            f"{case}: guest path/clock {field} differs",
        )
    period = number(metas["on"]["ticks_per_clock"])
    require(period == 500, f"{case}: unexpected clock")

    previous = [
        r
        for r in records(ref / "runs/on/m5out/prefix-events.csv")
        if r["kind"] == "SAVE"
    ]
    reference_injects = {
        number(r["sn"]): r for r in previous if r["stage"] == "inject"
    }
    reference_retires = {
        number(r["sn"]): r for r in previous if r["stage"] == "retire"
    }
    saves = {number(r["save_sn"]): r for r in opened(case, "on", "saves.csv")}
    require(
        set(saves) == set(reference_retires),
        f"{case}: SAVE retirement differs from measured baseline",
    )
    on = {}
    key = lambda x: (x["guest_ordinal"], x["pc"], x["pc_ordinal"])
    for row in opened(case, "on", "stage.csv"):
        s = stage(row)
        if s["borrowed"]:
            ref_row = wanted[s["sn"]]
            require(
                number(ref_row["retire_tick"]) == s["retire_tick"]
                and number(ref_row["pc"]) == s["pc"],
                f"{case}: ON differs from baseline",
            )
            require(
                key(s) not in on, f"{case}: duplicate retiring ON instruction"
            )
            on[key(s)] = s
    require(len(on) == total, f"{case}: only {len(on)} recorded ON owners")
    off = {}
    target_ordinals = {identity[0] for identity in on}
    for row in opened(case, "off", "stage.csv"):
        if int(row["guest_ordinal"]) not in target_ordinals:
            continue
        s = stage(row)
        require(
            key(s) in on and key(s) not in off and not s["borrowed"],
            f"{case}: bad PC/ordinal correspondence",
        )
        off[key(s)] = s
    require(set(off) == set(on), f"{case}: missing OFF stage records")
    alloc = {}
    for m, st in (("on", on), ("off", off)):
        sns = {i["sn"] for i in st.values()}
        alloc[m] = {
            number(r["sn"]): r
            for r in opened(case, m, "alloc.csv")
            if number(r["sn"]) in sns
        }
    anchors = {m: read_armed(case, m) for m in ("on", "off")}
    matched = []
    for identity, s in sorted(on.items()):
        old_row = wanted[s["sn"]]
        t = off[identity]
        row = dict(
            input=case,
            pc=hex(s["pc"]),
            symbol=old_row["function"],
            pc_ordinal=s["pc_ordinal"],
            guest_ordinal=s["guest_ordinal"],
            on_sn=s["sn"],
            off_sn=t["sn"],
            on_phys=s["phys"],
            off_phys=t["phys"],
            saved_arch=old_row["saved_arch"],
        )
        require(
            s["prev_guest_pc"] == t["prev_guest_pc"],
            "preceding guest PC differs",
        )
        row["prev_guest_pc"] = hex(s["prev_guest_pc"])
        for m, v in (("on", s), ("off", t)):
            require(
                v["rename_tick"] <= v["issue_tick"] <= v["retire_tick"],
                f"{case} {m}: stage order",
            )
            for event in ("rename", "issue", "retire"):
                row[f"{m}_{event}"] = cycles(
                    anchors[m], v[event + "_tick"], period
                )
            row[f"{m}_rename_to_issue"] = cycles(
                v["rename_tick"], v["issue_tick"], period
            )
            row[f"{m}_issue_to_retire"] = cycles(
                v["issue_tick"], v["retire_tick"], period
            )
            row[f"{m}_retire_gap"] = cycles(
                v["prev_guest_retire_tick"], v["retire_tick"], period
            )
            record = alloc[m].get(v["sn"])
            require(
                m == "off" or record is not None,
                f"{case}: missing ON shortage",
            )
            if record is not None:
                first = number(record["first_reject_tick"])
                require(
                    number(record["rename_tick"]) == v["rename_tick"]
                    and number(record["phys"]) == v["phys"],
                    "allocation identity",
                )
                require(
                    first
                    <= number(record["last_reject_tick"])
                    <= v["rename_tick"],
                    "bad wait chronology",
                )
                row[f"{m}_rejects"] = number(record["rejects"])
                row[f"{m}_first_shortage"] = cycles(anchors[m], first, period)
                row[f"{m}_wait_to_alloc"] = cycles(
                    first, v["rename_tick"], period
                )
                free = tick(record["first_free_tick"])
                row[f"{m}_wait_to_free"] = (
                    cycles(first, free, period) if free is not None else ""
                )
                if m == "off":
                    require(
                        free is not None and first <= free <= v["rename_tick"],
                        "ordinary register not seen by successful rename",
                    )
            else:
                row[f"{m}_rejects"] = 0
                row[f"{m}_first_shortage"] = ""
                row[f"{m}_wait_to_alloc"] = 0
                row[f"{m}_wait_to_free"] = 0
        for event in (
            "rename",
            "issue",
            "retire",
            "retire_gap",
            "rename_to_issue",
            "issue_to_retire",
        ):
            row[f"saved_{event}"] = row[f"off_{event}"] - row[f"on_{event}"]
        saven = number(old_row["save_sn"])
        retire = saves[saven]
        require(
            number(retire["owner_sn"]) == s["sn"]
            and number(retire["retire_tick"])
            == number(reference_retires[saven]["tick"]),
            "retired SAVE identity",
        )
        save_tick = number(reference_injects[saven]["tick"])
        require(
            save_tick <= number(retire["retire_tick"]) <= s["issue_tick"],
            "borrower issued before SAVE retired",
        )
        row.update(
            save_sn=saven,
            save_inject=cycles(anchors["on"], save_tick, period),
            save_retire=cycles(
                anchors["on"], number(retire["retire_tick"]), period
            ),
            save_retire_to_issue=cycles(
                number(retire["retire_tick"]), s["issue_tick"], period
            ),
        )
        matched.append(row)
    sampled = []
    seen = set()
    for record in opened(case, "on", "next.csv"):
        r = {k: number(v) for k, v in record.items() if v != ""}
        sn = r["save_sn"]
        require(sn not in seen, f"{case}: duplicate next sample")
        seen.add(sn)
        old_inj = reference_injects[sn]
        require(
            (
                number(old_inj["owner"]),
                number(old_inj["tick"]),
                number(old_inj["pc"]),
            )
            == (r["owner_sn"], r["inject_tick"], r["pc"]),
            f"{case}: injected SAVE identity",
        )
        elapsed = cycles(r["inject_tick"], r["sample_tick"], period)
        require(elapsed >= 1, "next sample predates injection")
        sampled.append(
            dict(
                input=case,
                save_sn=sn,
                owner_sn=r["owner_sn"],
                pc=hex(r["pc"]),
                inject_tick=r["inject_tick"],
                sample_tick=r["sample_tick"],
                sample_elapsed_cycles=elapsed,
                bank=r["bank"],
                free=r["free"],
                squashed=r["squashed"],
                renamed=r["renamed"],
                at_head=r["at_head"],
                retired_save=int(sn in saves),
                retired_owner=int(r["owner_sn"] in wanted),
            )
        )
    require(seen == set(reference_injects), f"{case}: missing next sample")
    require(
        not list(opened(case, "off", "next.csv"))
        and not list(opened(case, "off", "saves.csv")),
        "OFF observed borrowing",
    )
    return matched, sampled, metas


def analyze():
    allrows = []
    nextrows = []
    summary = {}
    for case in ("program", "dryer"):
        rows, samples, metas = summarize(case)
        allrows.extend(rows)
        nextrows.extend(samples)
        by_retirement = {}
        for label, entries in (
            ("all", samples),
            ("retired", [r for r in samples if r["retired_owner"]]),
            ("not_retired", [r for r in samples if not r["retired_owner"]]),
        ):
            next_tick = [r for r in entries if r["sample_elapsed_cycles"] == 1]
            by_retirement[label] = dict(
                n=len(entries),
                sampled_next_cycle=len(next_tick),
                free_without_redirect=sum(
                    r["free"] > 0 and not r["squashed"] for r in next_tick
                ),
                already_squashed=sum(r["squashed"] for r in next_tick),
                no_free_and_not_squashed=sum(
                    r["free"] == 0 and not r["squashed"] for r in next_tick
                ),
                original_owner_already_renamed=sum(
                    r["renamed"] for r in next_tick
                ),
            )
        summary[case] = dict(
            next_cycle_by_owner_retirement=by_retirement,
            guest=metas["on"],
            owners=len(rows),
            injected=len(samples),
            off_wait_counter=dict(
                Counter(r["off_wait_to_alloc"] for r in rows)
            ),
            saved_stage={
                s: dict(min=min(v), median=statistics.median(v), max=max(v))
                for s in ("rename", "issue", "retire")
                for v in [[r["saved_" + s] for r in rows]]
            },
            next_tick_distribution={
                str((elapsed, retired, has_free, squashed)): count
                for (elapsed, retired, has_free, squashed), count in sorted(
                    Counter(
                        (
                            r["sample_elapsed_cycles"],
                            r["retired_owner"],
                            int(r["free"] > 0),
                            r["squashed"],
                        )
                        for r in samples
                    ).items()
                )
            },
        )
    write_csv("borrower-pairs.csv", allrows)
    write_csv("all-next-cycle.csv", nextrows)
    shared = {r["pc"] for r in allrows if r["input"] == "program"} & {
        r["pc"] for r in allrows if r["input"] == "dryer"
    }
    write_csv(
        "shared-pcs.csv",
        sorted(
            (r for r in allrows if r["pc"] in shared),
            key=lambda r: (r["pc"], r["input"]),
        ),
    )
    (BATCH / "timing-summary.json").write_text(
        json.dumps(summary, indent=2) + "\n"
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    analyze()
