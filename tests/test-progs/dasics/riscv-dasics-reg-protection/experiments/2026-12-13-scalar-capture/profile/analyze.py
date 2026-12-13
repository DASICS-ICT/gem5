# SPDX-License-Identifier: BSD-3-Clause
"""Analyze committed scalar register dependencies in each s0 SAVE window."""

import csv
import gzip
import json
import re
import statistics as stats
import sys
from bisect import (
    bisect_left,
    bisect_right,
)
from collections import (
    Counter,
    defaultdict,
)
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = (
    Path(__file__).resolve().parents[3]
    / "build/runs/20261213-s0-real-profile-01"
)
WORKLOADS = (
    "program",
    "dryer",
    "byoudoin",
    "fallback",
    "dist",
    "dct",
    "setup",
    "chroma",
)
MODES = ("retire", "capture")
PERIOD = 500


def cycle(t):
    t = int(t)
    assert t % PERIOD == 0, t
    return t // PERIOD


def read(path):
    with path.open() as stream:
        yield from csv.DictReader(stream)


def write(path, data):
    if not data:
        return
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(data[0]))
        w.writeheader()
        w.writerows(data)


def debug_events(path):
    """Cross-check the FIFO, reason-specific returns, and IEW readiness."""
    enq = []
    deq = []
    returns = []
    captures = {}
    changes = defaultdict(dict)
    permits = {}
    ready = defaultdict(set)
    cur = None
    patterns = (
        re.compile(r"regreturn tid=0 bank=int phys=(\d+) reason=(\w+)"),
        re.compile(r"(Enqueue|Dequeue) integer P(\d+)"),
        re.compile(r"PRF save-capture tid=0 sn=(\d+)"),
        re.compile(
            r"PRF borrow-release tid=0 save=(\d+) owner=(\d+) operands_ready=(\d+)"
        ),
        re.compile(r"Sending instructions to commit, \[sn:(\d+)\]"),
        re.compile(
            r"Setting Destination Register (\d+) \((integer|floating_point)\)"
        ),
    )
    with gzip.open(path, "rt") as f:
        for line in f:
            if "regreturn tid=0 bank=int " in line:
                phys, reason = patterns[0].search(line).groups()
                assert reason in ("commit", "leave", "squash")
                returns.append(
                    (cycle(line.split(":", 1)[0]), int(phys), reason)
                )
            elif "queue integer P" in line:
                event, phys = patterns[1].search(line).groups()
                events = enq if event == "Enqueue" else deq
                events.append((cycle(line.split(":", 1)[0]), int(phys)))
            elif "PRF save-capture tid=0" in line:
                sn = int(patterns[2].search(line)[1])
                captures[sn] = cycle(line.split(":", 1)[0])
            elif "PRF save-" in line:
                m = re.search(
                    r"PRF save-(resident|cancel|retain|discard|free) tid=0 sn=(\d+) ",
                    line,
                )
                if m:
                    flags = changes[int(m[2])]
                    flags[m[1]] = cycle(line.split(":", 1)[0])
                    if m[1] == "resident":
                        flags["slot"] = re.search(r"addr=(0x[0-9a-f]+)", line)[
                            1
                        ]
                # Cache responses need not fall on a CPU edge.
                m = re.search(
                    r"PRF save-(send|complete) tid=0 sn=(\d+) .*retained=1",
                    line,
                )
                if m:
                    changes[int(m[2])][m[1] + "_tick"] = int(
                        line.split(":", 1)[0]
                    )
            elif "PRF borrow-release tid=0" in line:
                s, o, ok = map(int, patterns[3].search(line).groups())
                permits[s] = (cycle(line.split(":", 1)[0]), o, ok)
            elif "Sending instructions to commit, [sn:" in line:
                cur = (
                    cycle(line.split(":", 1)[0]),
                    int(patterns[4].search(line)[1]),
                )
            elif "Setting Destination Register" in line:
                m = patterns[5].search(line)
                if m:
                    assert cur and cycle(line.split(":", 1)[0]) == cur[0]
                    ready[cur].add(("G" if m[2] == "integer" else "F") + m[1])
    assert [(t, p) for t, p, reason in returns] == enq
    return returns, deq, captures, permits, ready, changes


def interval(seq, start, stop):
    return seq[bisect_left(seq, (start,)) : bisect_left(seq, (stop,))]


def parse_events(d):
    renames = {}
    wb = {}
    injections = {}
    for x in read(d / "timeline.csv"):
        t, sn = cycle(x["tick"]), int(x["sn"])
        if x["stage"] == "R":
            renames[sn] = t
            if x["s0"] == "1":
                injections[sn] = (t, int(x["owner"]), x["pc"])
        else:
            assert x["stage"] == "W"
            wb[sn] = t
    returns, deq, captured, permits, ready, changes = debug_events(
        d / "events.gz"
    )
    path = []
    index = {}
    for raw in read(d / "path.csv"):
        row = {
            k: int(v) if k not in ("kind", "pc", "op", "src", "dst") else v
            for k, v in raw.items()
        }
        sn = row["sn"]
        assert sn not in index and (not path or path[-1]["sn"] < sn)
        index[sn] = len(path)
        row["src"] = row["src"].split()
        row["dst"] = row["dst"].split()
        row["tick"] = cycle(row["tick"])
        # Synthetic prefixes have no Fetch timestamp. Never interpret
        # their signed 32-bit relative trace field as an absolute tick.
        if row["kind"] in ("S", "L"):
            row["rename"] = renames.get(sn)
        else:
            row["rename"] = cycle(row["rename"])
        row["issue"] = (
            cycle(row["issue"]) if row["issue"] < (1 << 63) else None
        )
        if sn in renames:
            assert row["rename"] == renames[sn]
        row["wb"] = wb.get(sn)
        if row["wb"] is not None:
            assert set(row["dst"]) & ready[row["wb"], sn], (d, row)
            assert row["wb"] <= row["tick"]
        path.append(row)
    return (
        path,
        index,
        renames,
        injections,
        returns,
        deq,
        captured,
        permits,
        changes,
    )


def dependence_window(path, index, owner, end):
    """Propagate RAW edges in program order, replacing tags after source reads."""
    root = path[index[owner]]
    assert len(root["dst"]) == 1
    taint = {root["dst"][0]: (0, owner, root["wb"])}
    deps = []
    younger = []
    ord_no = root["ordinal"]
    for j in range(index[owner] + 1, len(path)):
        row = path[j]
        if row["rename"] >= end:
            break
        # Only real guest instructions advance the ordinal.
        guest = row["kind"] in ("G", "B")
        ord_no += int(guest)
        assert ord_no == row["ordinal"]
        sn = row["sn"]
        parents = [taint[p] for p in row["src"] if p in taint]
        for p in row["dst"]:
            taint.pop(p, None)
        if not guest:
            continue
        younger.append(row)
        if not parents:
            continue
        depth = min(d for d, _, _ in parents) + 1
        if row["dst"]:
            assert row["wb"] is not None and len(row["dst"]) == 1, row
            assert row["rename"] <= row["issue"] <= row["wb"] <= row["tick"]
            for _, _, pred_wb in parents:
                assert pred_wb is not None and row["issue"] >= pred_wb
            for p in row["dst"]:
                taint[p] = (depth, sn, row["wb"])
        deps.append((row, depth, [p for _, p, _ in parents]))
    else:
        raise ValueError(f"Truncated observation at {owner}")
    return younger, deps


def profile(d, workload, mode):
    (
        path,
        index,
        renames,
        injected,
        returns,
        deq,
        captures,
        permits,
        changes,
    ) = parse_events(d)
    heads = []
    tails = []
    saves = {}
    loads = []
    for row in read(d / "committed.csv"):
        sn = int(row["sn"])
        item = path[index[sn]]
        assert row["pc"] == item["pc"] and cycle(row["tick"]) == item["tick"]
        if row["kind"] == "marker":
            if row["label"] == "start":
                heads.append(sn)
            if row["label"] == "end":
                tails.append(sn)
        elif row["bank"] == "G" and row["arch"] == "8":
            if row["kind"] == "SAVE":
                saves[sn] = row
            if row["kind"] == "LOAD":
                loads.append(row)
    assert len(heads) == len(tails) > 0
    assert set(saves) <= injected.keys()
    guest = {x["ordinal"]: x for x in path if x["kind"] in ("G", "B")}
    entries, dag = [], []
    for s, save in saves.items():
        prefix = path[index[s]]
        start, owner, pc = injected[s]
        root = path[index[owner]]
        a, stop = root["rename"], prefix["tick"]
        assert prefix["kind"] == "S" and prefix["rename"] == start
        assert root["save"] == s and root["kind"] == "B"
        assert pc == save["pc"] == root["pc"]
        assert root["dst"] == prefix["src"] == ["G" + save["phys"]]
        assert owner == int(save["owner"]) and renames[owner] == a
        call = bisect_left(tails, owner)
        assert heads[call] < s < owner < tails[call]
        entry = path[index[heads[call]]]
        origin = entry["tick"]
        release, linked, ready = permits[s]
        assert (
            linked == owner
            and start <= a < stop
            and start <= captures[s] <= stop
        )
        assert release <= root["issue"] <= root["wb"] <= root["tick"]
        if mode == "retire":
            assert release >= stop
        else:
            assert release >= captures[s]
        # On commit/leave the FIFO insertion follows Rename; squash returns
        # precede allocation. Count insertions and strictly usable IDs separately.
        give = [
            item
            for item in interval(returns, a, stop)
            if item[0] > a or item[2] != "squash"
        ]
        usable = [
            (t, p, reason)
            for t, p, reason in give
            if t + int(reason != "squash") < stop
        ]
        all_ids = [
            item
            for item in interval(returns, start, stop)
            if item[0] > start or item[2] != "squash"
        ]
        # No earlier same-cycle dequeue counts: the FIFO was empty
        # when the SAVE claimed a borrowed destination.
        alloc = interval(deq, start + 1, stop)
        available = [
            (t + int(reason != "squash"), p)
            for t, p, reason in all_ids
            if t + int(reason != "squash") < stop
        ]
        assert len(alloc) <= len(available)
        for (t, p), (ft, fp) in zip(alloc, available):
            assert t >= ft and p == fp, (workload, s, t, p, ft, fp)
        younger, deps = dependence_window(path, index, owner, stop)
        early = [
            (x, depth)
            for x, depth, _ in deps
            if x["wb"] is not None and x["wb"] < stop
        ]
        dep_allocs = {(t, f"G{p}") for t, p in alloc}
        for row, depth, parents in deps:
            dag.append(
                dict(
                    workload=workload,
                    mode=mode,
                    call=call + 1,
                    save_sn=s,
                    owner_sn=owner,
                    owner_pc=pc,
                    sn=row["sn"],
                    ordinal=row["ordinal"],
                    pc=row["pc"],
                    op=row["op"],
                    depth=depth,
                    parents=" ".join(map(str, parents)),
                    src=" ".join(row["src"]),
                    dst=" ".join(row["dst"]),
                    rename=row["rename"],
                    issue=row["issue"],
                    wb=row["wb"],
                    S=stop,
                    wb_before=int(row["wb"] is not None and row["wb"] < stop),
                    wb_from_save=(
                        None if row["wb"] is None else row["wb"] - stop
                    ),
                )
            )
        entries.append(
            dict(
                workload=workload,
                mode=mode,
                call=call + 1,
                pc=pc,
                op=root["op"],
                ordinal=root["ordinal"],
                digest=root["digest"],
                save_sn=s,
                owner_sn=owner,
                phys=root["dst"][0],
                gate_start=origin,
                inject=start,
                owner_rename=a,
                capture=captures[s],
                permit=release,
                operands_ready=ready,
                owner_issue=root["issue"],
                owner_wb=root["wb"],
                owner_retire=root["tick"],
                save_retire=stop,
                window=stop - a,
                issue_before=int(root["issue"] < stop),
                root_wb_before=int(root["wb"] < stop),
                returns_before_owner=len(all_ids) - len(give),
                enqueued=len(give),
                commit_returns=sum(why == "commit" for _, _, why in give),
                squash_returns=sum(why == "squash" for _, _, why in give),
                leave_returns=sum(why == "leave" for _, _, why in give),
                usable=len(usable),
                distinct_usable=len({p for _, p, _ in usable}),
                usable_from_inject=len(available),
                dequeued_from_inject=len(alloc),
                younger_renamed=len(younger),
                dep_renamed=len(deps),
                dep_register_writers=sum(bool(x["dst"]) for x, _, _ in deps),
                same_cycle_wb=sum(x["wb"] == stop for x, _, _ in deps),
                early_wb=len(early),
                direct_wb=sum(depth == 1 for _, depth in early),
                indirect_wb=sum(depth > 1 for _, depth in early),
                early_normal_int=sum(
                    any((x["rename"], p) in dep_allocs for p in x["dst"])
                    for x, _ in early
                ),
                early_borrowed=sum(x["kind"] == "B" for x, _ in early),
                early_fp=sum(
                    any(p.startswith("F") for p in x["dst"]) for x, _ in early
                ),
                max_depth=max((d for _, d in early), default=0),
            )
        )
    attempts = []
    tagged = {
        path[index[int(row["sn"])]]["restore"]: int(row["sn"])
        for row in loads
        if path[index[int(row["sn"])]]["restore"]
    }
    assert tagged.keys() <= injected.keys()
    recovered_without_tag = {}
    for load in loads:
        ident = int(load["sn"])
        if path[index[ident]]["restore"]:
            continue
        call = bisect_right(heads, ident)
        if any(heads[call - 1] < x < ident for x in saves):
            continue
        # A completed store clears the tag. Preserve this weaker evidence
        # separately: same call and slot, unique completed retained store.
        candidates = [
            sn
            for sn in injected
            if heads[call - 1] < sn < ident
            and changes.get(sn, {}).get("slot") == load["ea"]
            and "cancel" in changes[sn]
            and "retain" in changes[sn]
            and changes[sn].get("complete_tick", int(load["tick"]))
            < int(load["tick"])
        ]
        if len(candidates) == 1:
            recovered_without_tag[candidates[0]] = ident
    for sn, (t, owner, pc) in injected.items():
        flags = changes.get(sn, {})
        assert (sn in saves) != ("cancel" in flags), (workload, sn, flags)
        if sn in tagged:
            assert sn in captures and "resident" in flags
        attempts.append(
            dict(
                workload=workload,
                mode=mode,
                call=bisect_right(heads, sn),
                save_sn=sn,
                owner_sn=owner,
                pc=pc,
                inject=t,
                owner_rename=renames.get(owner),
                capture=captures.get(sn),
                permit=permits[sn][0] if sn in permits else None,
                resident=flags.get("resident"),
                cancel=flags.get("cancel"),
                discard=flags.get("discard"),
                retain=flags.get("retain"),
                freed=flags.get("free"),
                retired=int(sn in saves),
                slot=flags.get("slot"),
                retained_send_tick=flags.get("send_tick"),
                retained_complete_tick=flags.get("complete_tick"),
                tagged_load_sn=tagged.get(sn),
                same_slot_untagged_load_sn=recovered_without_tag.get(sn),
            )
        )
    misc = dict(
        injections=len(injected),
        squashed=len(injected) - len(saves),
        captured_squashed=len(
            (injected.keys() - saves.keys()) & captures.keys()
        ),
        tagged_load_from_squashed=len(tagged.keys() - saves.keys()),
        same_slot_untagged_load=len(recovered_without_tag),
        s0_loads=len(loads),
        s0_saves=len(saves),
    )
    return entries, dag, guest, misc, attempts


def signature(x):
    return tuple(x[k] for k in ("ordinal", "digest", "pc", "upc", "op"))


def summarize(workload, mode, profile_data):
    entries, dag, guest, misc, _ = profile_data
    result = dict(workload=workload, mode=mode, **misc)
    for key in (
        "enqueued",
        "usable",
        "distinct_usable",
        "commit_returns",
        "squash_returns",
        "leave_returns",
        "usable_from_inject",
        "returns_before_owner",
        "younger_renamed",
        "dep_renamed",
        "dep_register_writers",
        "early_wb",
        "same_cycle_wb",
        "direct_wb",
        "indirect_wb",
        "early_normal_int",
        "early_borrowed",
        "early_fp",
        "root_wb_before",
        "issue_before",
    ):
        result[key] = sum(e[key] for e in entries)
    for key in ("window", "enqueued", "usable", "early_wb"):
        a = [e[key] for e in entries]
        result["mean_" + key] = stats.mean(a) if a else None
        result["median_" + key] = stats.median(a) if a else None
        result["min_" + key] = min(a, default=None)
        result["max_" + key] = max(a, default=None)
    result["with_early"] = sum(e["early_wb"] > 0 for e in entries)
    result["with_usable"] = sum(e["usable"] > 0 for e in entries)
    result["max_depth"] = max((e["max_depth"] for e in entries), default=0)
    return result


def align(old, new, work):
    """Match retired guest instructions by position and path, never by SN."""
    old_e, _, old_g, _, _ = old
    new_e, new_d, new_g, _, _ = new
    before = {e["ordinal"]: e for e in old_e}
    common = []
    paired_deps = []
    by_save = defaultdict(list)
    for row in new_d:
        if row["wb"] is not None:
            by_save[row["save_sn"]].append(row)
    for b in new_e:
        pos = b["ordinal"]
        if pos not in before:
            continue
        a = before[pos]
        if a["call"] != b["call"] or signature(old_g[pos]) != signature(
            new_g[pos]
        ):
            continue
        record = dict(
            workload=work, call=b["call"], ordinal=pos, pc=b["pc"], op=b["op"]
        )
        for k in (
            "inject",
            "owner_rename",
            "owner_issue",
            "owner_wb",
            "owner_retire",
            "save_retire",
        ):
            record[k + "_lead_from_gate"] = (
                a[k] - a["gate_start"] - b[k] + b["gate_start"]
            )
            record[k + "_lead_from_rename"] = (
                a[k] - a["owner_rename"] - b[k] + b["owner_rename"]
            )
        record.update(
            old_usable=a["usable"],
            new_usable=b["usable"],
            old_early_wb=a["early_wb"],
            new_early_wb=b["early_wb"],
        )
        common.append(record)
        for dep in by_save[b["save_sn"]]:
            p = dep["ordinal"]
            x = old_g.get(p)
            y = new_g[p]
            if not x or signature(x) != signature(y) or x["wb"] is None:
                continue
            # Retain both timestamps even if the dependency was never
            # completed before its SAVE or did not move earlier.
            paired_deps.append(
                dict(
                    workload=work,
                    call=b["call"],
                    owner_pc=b["pc"],
                    owner_ordinal=pos,
                    pc=y["pc"],
                    ordinal=p,
                    op=y["op"],
                    depth=dep["depth"],
                    old_sn=x["sn"],
                    new_sn=y["sn"],
                    wb_before=dep["wb_before"],
                    old_wb_from_save=x["wb"] - a["save_retire"],
                    new_wb_from_save=y["wb"] - b["save_retire"],
                    wb_lead_from_gate=x["wb"]
                    - a["gate_start"]
                    - y["wb"]
                    + b["gate_start"],
                    wb_lead_from_rename=x["wb"]
                    - a["owner_rename"]
                    - y["wb"]
                    + b["owner_rename"],
                )
            )
    return common, paired_deps


def chroma_cohort(profiles, windows):
    """Post-hoc timing evidence for the repeated 34-cycle gate slowdown."""
    anchors = (
        "0xb762c",
        "0xb751c",
        "0xb753c",
        "0xb754e",
        "0xb7588",
        "0xb75cc",
        "0xb75ce",
        "0xb75d4",
        "0xb75dc",
    )
    cohort = {int(w["call"]) for w in windows if w["saved"] == -34}
    by_version = []
    for entries, _, guest, _, _ in profiles:
        sample = {}
        for e in entries:
            call = e["call"]
            if call not in cohort:
                continue
            assert e["pc"] == anchors[0]
            rows = {}
            for n in range(e["ordinal"], e["ordinal"] + 150):
                if n in guest and guest[n]["pc"] in anchors:
                    rows.setdefault(guest[n]["pc"], guest[n])
            assert len(rows) == len(anchors)
            for pc, row in rows.items():
                sample[call, pc] = (row, e["gate_start"])
        by_version.append(sample)
    old, new = by_version
    assert len(cohort) * len(anchors) == len(old) == len(new)
    results = []
    for call in sorted(cohort):
        for pc in anchors:
            a, start = old[call, pc]
            b, end = new[call, pc]
            assert signature(a) == signature(b)
            item = dict(
                call=call,
                pc=pc,
                op=b["op"],
                ordinal=b["ordinal"],
                old_sn=a["sn"],
                new_sn=b["sn"],
                old_src=" ".join(a["src"]),
                old_dst=" ".join(a["dst"]),
                new_src=" ".join(b["src"]),
                new_dst=" ".join(b["dst"]),
            )
            for event in ("rename", "issue", "wb", "tick"):
                name = "retire" if event == "tick" else event
                item["old_" + name] = a[event] - start
                item["new_" + name] = b[event] - end
                item["lead_" + name] = a[event] - start - b[event] + end
            results.append(item)
    return results


def nested_borrowers(profiles, windows, matched, cases):
    """Check whether the matched dependent add waited for another SAVE."""
    win = {int(w["call"]): w["saved"] for w in windows}
    by_mode = {}
    for mode, profile_data, case in zip(MODES, profiles, cases):
        d = case / "m5out"
        deps = {x["sn"]: x for x in profile_data[1]}
        saves = {
            int(x["owner"]): x
            for x in read(d / "committed.csv")
            if x["kind"] == "SAVE"
        }
        by_mode[mode] = deps, saves
    result = []
    for match in matched:
        if match["pc"] != "0xb754e":
            continue
        row = dict(
            call=match["call"],
            gate_saved=win[match["call"]],
            owner_pc=match["owner_pc"],
            ordinal=match["ordinal"],
            pc=match["pc"],
            op=match["op"],
        )
        for mode, key in zip(MODES, ("old_sn", "new_sn")):
            deps, saves = by_mode[mode]
            sn = match[key]
            x = deps[sn]
            s = x["S"]
            (parent,) = (deps[int(p)] for p in x["parents"].split())
            assert parent["pc"] == "0xb754c"
            row[mode + "_sn"] = sn
            row[mode + "_parent_wb_minus_S"] = parent["wb"] - s
            row[mode + "_saved_arch"] = (
                saves[sn]["arch"] if sn in saves else None
            )
            row[mode + "_other_save_minus_S"] = (
                cycle(saves[sn]["tick"]) - s if sn in saves else None
            )
            row[mode + "_issue_minus_S"] = x["issue"] - s
            row[mode + "_wb_minus_S"] = x["wb"] - s
        result.append(row)
    return result


def pair(work):
    cases = [HERE / v / work for v in MODES]
    profiles = [
        profile(case / "m5out", work, mode) for case, mode in zip(cases, MODES)
    ]
    old, new = (
        json.loads((case / "verified.json").read_text()) for case in cases
    )
    perf = dict(workload=work, calls=old["calls"])
    assert old["calls"] == new["calls"]
    for k in ("full_cycles", "window_cycles", "outside_windows_cycles"):
        perf["retire_" + k] = old[k]
        perf["capture_" + k] = new[k]
        perf["saved_" + k] = old[k] - new[k]
    perf["saved_pct"] = 100 * perf["saved_full_cycles"] / old["full_cycles"]
    assert perf["saved_full_cycles"] == (
        perf["saved_window_cycles"] + perf["saved_outside_windows_cycles"]
    )
    windows = []
    for a, b in zip(*(read(case / "windows.csv") for case in cases)):
        assert a["call"] == b["call"]
        x, y = int(a["window_cycles"]), int(b["window_cycles"])
        windows.append(
            dict(workload=work, call=a["call"], old=x, new=y, saved=x - y)
        )
    assert len(windows) == old["calls"]
    assert sum(w["saved"] for w in windows) == perf["saved_window_cycles"]
    common, all_deps = align(*profiles, work)
    paired_deps = [dep for dep in all_deps if dep["wb_before"]]
    perf.update(
        old_s0=len(profiles[0][0]),
        new_s0=len(profiles[1][0]),
        aligned_s0=len(common),
        aligned_early=len(paired_deps),
        old_after_new_before=sum(
            x["old_wb_from_save"] >= 0 for x in paired_deps
        ),
        earlier_from_gate=sum(x["wb_lead_from_gate"] > 0 for x in paired_deps),
        earlier_from_rename=sum(
            x["wb_lead_from_rename"] > 0 for x in paired_deps
        ),
        qemu_files_each=new["qemu_matches"],
    )
    for k in (
        "owner_issue_lead_from_rename",
        "owner_wb_lead_from_rename",
        "owner_retire_lead_from_rename",
    ):
        perf[k] = stats.mean(x[k] for x in common) if common else None
    summaries = [summarize(work, v, x) for v, x in zip(MODES, profiles)]
    a, b = summaries
    overview = dict(
        workload=work,
        calls=old["calls"],
        retired_s0_old=a["s0_saves"],
        retired_s0_new=b["s0_saves"],
        paired_s0=len(common),
        avg_returns_old=a["mean_enqueued"],
        avg_returns_new=b["mean_enqueued"],
        avg_usable_old=a["mean_usable"],
        avg_usable_new=b["mean_usable"],
        avg_unique_usable_new=(
            b["distinct_usable"] / b["s0_saves"] if b["s0_saves"] else None
        ),
        direct_before=b["direct_wb"] if b["s0_saves"] else None,
        indirect_before=b["indirect_wb"] if b["s0_saves"] else None,
        matched_early_wb=len(paired_deps) if common else None,
        gate_saved=perf["saved_window_cycles"],
        outside_saved=perf["saved_outside_windows_cycles"],
        retire_roi=old["full_cycles"],
        capture_roi=new["full_cycles"],
        roi_saved=perf["saved_full_cycles"],
        roi_saved_pct=perf["saved_pct"],
    )
    sites = []
    for pc in sorted({r["pc"] for mode in profiles for r in mode[0]}):
        for mode, data in zip(MODES, profiles):
            cases_at_pc = [r for r in data[0] if r["pc"] == pc]
            if not cases_at_pc:
                continue
            sites.append(
                dict(
                    workload=work,
                    mode=mode,
                    pc=pc,
                    op=cases_at_pc[0]["op"],
                    n=len(cases_at_pc),
                    mean_enqueued=stats.mean(
                        r["enqueued"] for r in cases_at_pc
                    ),
                    mean_usable=stats.mean(r["usable"] for r in cases_at_pc),
                    mean_window=stats.mean(r["window"] for r in cases_at_pc),
                    mean_issue_from_save=stats.mean(
                        r["owner_issue"] - r["save_retire"]
                        for r in cases_at_pc
                    ),
                    root_wb_before=sum(
                        r["root_wb_before"] for r in cases_at_pc
                    ),
                    direct=sum(r["direct_wb"] for r in cases_at_pc),
                    indirect=sum(r["indirect_wb"] for r in cases_at_pc),
                    same_cycle=sum(r["same_cycle_wb"] for r in cases_at_pc),
                    with_early=sum(r["early_wb"] > 0 for r in cases_at_pc),
                )
            )
    return dict(
        overview=[overview],
        performance=[perf],
        windows=windows,
        sites=sites,
        chroma_34=chroma_cohort(profiles, windows) if work == "chroma" else [],
        chroma_add=(
            nested_borrowers(profiles, windows, all_deps, cases)
            if work == "chroma"
            else []
        ),
        summary=summaries,
        owners=[e for x in profiles for e in x[0]],
        attempts=[e for x in profiles for e in x[4]],
        dependencies=[e for x in profiles for e in x[1]],
        matched=common,
        matched_writers=all_deps,
    )


def report(workloads, output):
    with ProcessPoolExecutor(max_workers=min(8, len(workloads))) as pool:
        results = list(pool.map(pair, workloads))
    output.mkdir(exist_ok=False)
    for name in results[0]:
        combined = [item for result in results for item in result[name]]
        write(output / (name + ".csv"), combined)
    for result in results:
        print(result["performance"][0])
        print(result["summary"][1])


if __name__ == "__main__":
    assert __debug__
    report(sys.argv[2:] or WORKLOADS, HERE / sys.argv[1])
