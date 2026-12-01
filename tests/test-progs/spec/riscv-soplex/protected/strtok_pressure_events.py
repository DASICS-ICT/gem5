# SPDX-License-Identifier: BSD-3-Clause
"""Attribute O3 integer allocation and retention events to real strtok calls."""

import csv
import gzip
from array import array
from bisect import (
    bisect_left,
    bisect_right,
)
from collections import Counter
from dataclasses import (
    dataclass,
    field,
)
from pathlib import Path

SAVED = (8, 9, *range(18, 28))
PREFIX = (
    "strtok_gate",
    "gate_proreg_g",
    "gate_proreg_f",
    "gate_clr_g",
    "gate_clr_f",
    "gate_call",
    "b_strtok",
    "b___strtok_r",
)
SUFFIX = ("gate_return", "gate_leave", "gate_ret")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def events(path, retirement):
    previous = -1
    with gzip.open(path, "rt") as source:
        for line in source:
            stamp, _, text = line.rstrip().split(": ", 2)
            if text.startswith("PRF retire ") != retirement:
                continue
            name, kind, *fields = text.split()
            data = {
                key: int(value, 0)
                for key, value in (f.split("=", 1) for f in fields)
            }
            tick = int(stamp)
            check(
                name == "PRF" and data["tid"] == 0 and tick >= previous,
                f"Invalid single-thread event at {stamp}",
            )
            previous = tick
            yield tick, kind, data


@dataclass
class Call:
    row: dict
    start: int
    end: int = 0
    proreg: int = 0
    leave: int = 0
    # Retired B instruction sequence numbers are sparse across squashes.
    b_sns: array = field(default_factory=lambda: array("Q"))
    b_pcs: array = field(default_factory=lambda: array("Q"))
    saved: dict = field(default_factory=dict)
    first_write: dict = field(default_factory=dict)
    deferred: set = field(default_factory=set)
    held: set = field(default_factory=set)
    released: set = field(default_factory=set)

    def committed_b_pc(self, sn):
        i = bisect_left(self.b_sns, sn)
        if i < len(self.b_sns) and self.b_sns[i] == sn:
            return self.b_pcs[i]
        return None


def row_for(item):
    row = {
        name: (
            value
            if name in ("category", "call_pc", "resume_pc")
            else int(value)
        )
        for name, value in item.items()
    }
    check(
        row["saved_cycles"] == row["sw_cycles"] - row["hw_cycles"],
        "Invalid archived cycle difference",
    )
    for name in (
        "peak_held",
        "b_requests",
        "b_rename_samples",
        "overlap_samples",
        "b_rejects",
        "committed_b_rejects",
        "overlap_rejects",
        "wrong_path_renames",
        "wrong_path_rejects",
        "foreign_hold_samples",
    ):
        row[name] = 0
    for name in (
        "min_free_before",
        "min_free_after",
        "min_held",
        "min_pc",
        "min_arch",
        "min_sn",
        "min_tick",
    ):
        row[name] = None
    return row


def retired_calls(path, reference, markers, sites, b_start, b_end):
    # The first pass establishes committed dynamic identities. Wall-clock
    # caller windows alone would discard early Rename and late commit feedback.
    names = {pc: label for label, pc in markers.items()}
    resumes = set(sites.values())
    calls, seen = [], Counter()
    active, last_sn = None, -1
    for tick, _, data in events(path, True):
        pc, sn = data["pc"], data["sn"]
        check(sn > last_sn, f"Retirements out of order at SN {sn}")
        last_sn = sn
        if pc in sites:
            check(
                active is None and len(calls) < len(reference),
                "Nested or unexpected protected call",
            )
            row = row_for(reference[len(calls)])
            seen[pc] += 1
            check(
                (
                    row["call"],
                    row["site_occurrence"],
                    int(row["call_pc"], 16),
                    int(row["resume_pc"], 16),
                    row["hw_call_tick"],
                )
                == (len(calls) + 1, seen[pc], pc, sites[pc], tick),
                f"Caller or retirement tick mismatch at call {row['call']}",
            )
            active = Call(row, sn)
            calls.append(active)
            inside = []
        elif pc in resumes:
            check(active is not None, "Continuation without a caller")
            row = active.row
            check(
                pc == int(row["resume_pc"], 16)
                and tick == row["hw_resume_tick"],
                f"Continuation mismatch at call {row['call']}",
            )
            kind, result = row["category"].split("_")
            selected = ["next_input"] if kind == "next" else []
            if result == "null":
                selected.append("null_result")
            check(
                inside == [*PREFIX, *selected, *SUFFIX] and active.b_sns,
                f"Unexpected retired path at call {row['call']}",
            )
            active.end, active = sn, None
        elif active is not None:
            label = names.get(pc)
            if label:
                inside.append(label)
            if label == "gate_proreg_g":
                active.proreg = sn
            elif label == "gate_leave":
                active.leave = sn
            if b_start <= pc < b_end:
                active.b_sns.append(sn)
                active.b_pcs.append(pc)
        else:
            check(
                names.get(pc) in ("main", "strtok"),
                f"Unexpected retirement outside protected calls: {pc:#x}",
            )
    check(
        active is None and len(calls) == len(reference) and calls,
        "Incomplete protected call sequence",
    )
    return calls


def analyze_events(
    trace, paired_csv, markers, sites, b_start, b_end, *, diagnostics=None
):
    """Return one row per archived call; free_before includes its requested slot."""
    with Path(paired_csv).open(newline="") as stream:
        calls = retired_calls(
            trace, list(csv.DictReader(stream)), markers, sites, b_start, b_end
        )
    starts = [c.start for c in calls]
    # phys -> (PROREG SN, architectural register). A later speculative call
    # may have started Rename while the earlier LEAVE awaits commit feedback.
    owners = {}
    global_held = set()
    exterior = Counter()
    for tick, kind, data in events(trace, False):
        sn = data["sn"]
        i = bisect_right(starts, sn) - 1
        c = calls[i] if i >= 0 and sn < calls[i].end else None
        if kind in ("protect", "hold", "release"):
            check(c is not None, f"Unowned {kind} at SN {sn}")
            arch, phys = data["arch"], data["phys"]
            owner = (c.proreg, arch)
            if kind == "protect":
                check(
                    sn == c.proreg
                    and arch in SAVED
                    and arch not in c.saved
                    and phys not in owners,
                    f"Invalid PROREG ownership at SN {sn}",
                )
                c.saved[arch] = phys
                owners[phys] = owner
            elif kind == "hold":
                check(
                    owners.get(phys) == owner
                    and c.first_write.get(arch) == (sn, phys)
                    and arch not in c.deferred,
                    f"Invalid delayed reclaim at SN {sn}",
                )
                c.held.add(phys)
                c.deferred.add(arch)
                global_held.add(phys)
                c.row["peak_held"] = max(c.row["peak_held"], len(c.held))
            else:
                check(
                    sn == c.leave
                    and owners.get(phys) == owner
                    and arch not in c.released,
                    f"Invalid LEAVE ownership at SN {sn}",
                )
                del owners[phys]
                c.released.add(arch)
                c.held.discard(phys)
                global_held.discard(phys)
            continue

        check(
            kind in ("reject", "rename"), f"Unexpected compact event: {kind}"
        )
        pc = data["pc"]
        if not (b_start <= pc < b_end) or c is None:
            exterior[kind] += 1
            continue
        row = c.row
        committed = c.committed_b_pc(sn)
        check(
            committed is None or committed == pc, f"B PC mismatch at SN {sn}"
        )
        row["b_requests"] += 1
        if kind == "reject":
            check(
                0 <= data["free"] < data["need"], "Spurious integer rejection"
            )
            row["b_rejects"] += 1
            if committed is None:
                row["wrong_path_rejects"] += 1
            else:
                row["committed_b_rejects"] += 1
                row["overlap_rejects"] += bool(c.held)
            continue
        free = data["free"]
        check(
            0 <= free < 128 and data["old"] != data["new"],
            "Invalid integer allocation",
        )
        if committed is None:
            row["wrong_path_renames"] += 1
            continue
        row["b_rename_samples"] += 1
        if data["arch"] in SAVED:
            c.first_write.setdefault(data["arch"], (sn, data["old"]))
        if len(global_held) > len(c.held):
            row["foreign_hold_samples"] += 1
        if not c.held:
            continue
        row["overlap_samples"] += 1
        if row["min_free_after"] is None or free < row["min_free_after"]:
            row.update(
                min_free_before=free + 1,
                min_free_after=free,
                min_held=len(c.held),
                min_pc=hex(pc),
                min_arch=data["arch"],
                min_sn=sn,
                min_tick=tick,
            )

    for c in calls:
        check(
            c.saved.keys() == c.released == set(SAVED)
            and not c.held
            and c.first_write.keys() == c.deferred
            and c.row["b_rename_samples"],
            f"Incomplete protection lifecycle in call {c.row['call']}",
        )
        c.row["held_arches"] = ";".join(
            f"s{i}" for i, arch in enumerate(SAVED) if arch in c.deferred
        )
    check(
        not owners and not global_held,
        "Physical ownership survived the last LEAVE",
    )
    if diagnostics is not None:
        diagnostics.update(outside_call_or_non_b_events=dict(exterior))
    return [c.row for c in calls]
