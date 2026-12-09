# SPDX-License-Identifier: BSD-3-Clause
"""Validate six H.264 budget executions and report savings in CPU cycles."""

import argparse
import configparser
import csv
import filecmp
import json
import os
import re
from collections import (
    Counter,
    defaultdict,
)
from dataclasses import dataclass
from pathlib import Path

MODES = {"sw": None, "k0": 0, "k1": 1, "k2": 2, "k4": 4, "unlimited": -1}
FUNCTIONS = ("setup", "chroma")
HARDWARE_REGS = ("proreg_g", "proreg_f", "clr_g", "clr_f")
FULL_FIELDS = ("tick", "sn", "pc", "kind", "owner", "bank")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def rows(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def doc(path):
    return json.loads(path.read_text())


def table(path, data, fields=None):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=fields or list(data[0]), lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(data)


def num(value):
    return int(value, 0)


def ref_inputs(batch, prior):
    work = batch / "reference/work"
    for name in ("heldout-output.bin", "heldout-meta.txt"):
        require(
            filecmp.cmp(
                work / name, prior / "reference/work" / name, shallow=False
            ),
            f"Copied QEMU reference differs: {name}",
        )
        require(
            filecmp.cmp(
                work / name, prior / "plain/work" / name, shallow=False
            ),
            f"Relocated QEMU results differ: {name}",
        )
    meta = dict(
        line.split()
        for line in (work / "heldout-meta.txt").read_text().splitlines()
    )
    require(
        [
            int(meta[k])
            for k in (
                "frame",
                "first_mb",
                "next_mb",
                "begin_visit",
                "end_visit",
                "luma_bytes",
                "chroma_bytes",
                "bitstream_bits",
                "bitstream_bytes",
                "pending_skips",
            )
        ]
        == [2, 0, 7, 199, 206, 1792, 896, 183, 23, 0],
        "Unexpected reference ROI",
    )
    require(
        (work / "heldout-output.bin").stat().st_size == 2711,
        "Incomplete frame",
    )
    gold = rows(batch / "reference/qemu-roi.csv")
    require(
        gold == rows(prior / "reference/qemu-roi.csv"),
        "Different QEMU reference calls",
    )
    seq = [(int(r["visit"]), r["function"]) for r in gold]
    require(
        Counter(seq)
        == Counter(
            {
                (v, k): 2 if k == "setup" else 40
                for v in range(199, 206)
                for k in FUNCTIONS
            }
        ),
        "Unexpected QEMU case mixture",
    )
    return work, seq


def platform(batch, prior, mode):
    case = batch / mode
    prev = "sw" if mode == "sw" else "immediate"
    root = prior / prev
    cfg = configparser.ConfigParser(interpolation=None)
    config0 = configparser.ConfigParser(interpolation=None)
    with (case / "m5out/config.ini").open() as f:
        cfg.read_file(f)
    with (root / "m5out/config.ini").open() as f:
        config0.read_file(f)
    cpu = cfg["system.cpu"]
    require(
        cpu.getboolean("dasicsSaveProbe") == (mode != "sw"),
        f"{mode}: wrong master setting",
    )
    require(
        [
            cpu.getint(n)
            for n in (
                "numThreads",
                "numROBEntries",
                "numPhysIntRegs",
                "numPhysFloatRegs",
                "dasicsNumBorrowCandidates",
            )
        ]
        == [1, 96, 128, 160, 31],
        f"{mode}: changed O3 parameters",
    )
    limit = -1 if mode == "sw" else MODES[mode]
    require(
        cpu.getint("dasicsIntLoanBudget") == limit,
        f"{mode}: incorrect experiment budget",
    )
    require(
        cfg[cpu["clk_domain"]].getint("clock") == 500,
        f"{mode}: wrong core clock",
    )
    require(
        cfg["system.workload"].getboolean("dasics_init"),
        "Uninitialized DASICS",
    )
    # Each pair reuses the reference ELF and argv. Only output locations
    # and the isolated model's budget may vary across their config files.
    ignore = {"cwd", "output", "errout", "dasicsintloanbudget"}

    def profile(cp):
        return {
            (section, key): value
            for section in cp.sections()
            for key, value in cp[section].items()
            if key not in ignore
        }

    actual, expected = profile(cfg), profile(config0)
    require(
        actual == expected,
        f"{mode}: resource/config mismatch {set(actual.items()) ^ set(expected.items())}",
    )
    guest = Path(cfg["system.cpu.workload"]["executable"])
    original_guest = Path(config0["system.cpu.workload"]["executable"])
    require(
        filecmp.cmp(guest, original_guest, shallow=False),
        f"{mode}: guest image differs",
    )
    require(
        (case / "exit-code").read_text().strip() == "0",
        f"{mode}: process failed",
    )
    require(
        len(
            re.findall(
                r"^Exiting @ tick \d+ because exiting with last active thread context\. Guest exit code: 0$",
                (case / "gem5.log").read_text(),
                re.M,
            )
        )
        == 1,
        f"{mode}: no verified guest exit",
    )


@dataclass
class Timing:
    calls: list
    blocks: list
    events: list
    saves: dict
    loads: dict
    cycles: int
    begin: tuple
    end: tuple


def timing(batch, prior, ref_work, gold, mode):
    case = batch / mode
    platform(batch, prior, mode)
    for name in ("heldout-output.bin", "heldout-meta.txt"):
        require(
            filecmp.cmp(case / "work" / name, ref_work / name, shallow=False),
            f"{mode}: QEMU {name} mismatch",
        )
    previous = "sw" if mode == "sw" else "immediate"
    points = {
        k: int(v, 0) if isinstance(v, str) else v
        for k, v in doc(case / "markers.json").items()
    }
    require(
        points == doc(prior / previous / "markers.json"),
        f"{mode}: guest marker PCs differ",
    )
    seqs, starts, body = {}, {}, {}
    for func, symbol in (
        ("setup", "b_SetupFastFullPelSearch"),
        ("chroma", "b_chroma"),
    ):
        labels = [f"{func}_gate"]
        if mode != "sw":
            labels.extend(
                f"{func}_{k}" for k in ("regloan_cfg", *HARDWARE_REGS)
            )
        labels.extend([f"{func}_dasicscall", symbol, f"{func}_return_gate"])
        if mode != "sw":
            labels.append(f"{func}_leave")
        labels.append(f"{func}_gate_ret")
        seqs[func] = list(dict.fromkeys(points[n] for n in labels))
        starts[seqs[func][0]] = func
        body[func] = (points[f"__{func}_text_lo"], points[f"__{func}_text_hi"])
    events = rows(case / "m5out/roi-retire.csv")
    require(
        events
        and events[0]["kind"] == "begin"
        and events[-1]["kind"] == "end",
        f"{mode}: incomplete trace",
    )
    calls = []
    visit = 198
    gate = None
    index = 0
    count = Counter()
    boundaries = []
    sequence = []
    saves = {}
    borrowers = {}
    loads = {}
    last_tick = last_sn = -1
    last_kind = last_pc = None
    protect_index = {v: k for k, v in points.items() if k.endswith("proreg_g")}
    for r in events:
        tick, sn, pc = map(num, (r["tick"], r["sn"], r["pc"]))
        kind = r["kind"]
        require(
            tick >= last_tick
            and (
                sn > last_sn
                or (
                    sn == last_sn
                    and pc == last_pc
                    and last_kind == "marker"
                    and kind == "borrower"
                )
            ),
            f"{mode}: non-monotonic event {r}",
        )
        last_tick, last_sn, last_kind, last_pc = tick, sn, kind, pc
        if kind in ("begin", "mb", "end"):
            require(
                not gate and pc == points["heldout_mb_boundary"],
                f"{mode}: bad macroblock boundary",
            )
            visit += 1
            boundaries.append((tick, sn))
        elif kind == "marker":
            if gate is None:
                require(pc in starts, f"{mode}: unexpected marker {r}")
                gate = starts[pc]
                index = 0
                count[gate] += 1
                sequence.append((visit, gate))
                current = dict(
                    mode=mode,
                    function=gate,
                    call=count[gate],
                    mb=visit - 199,
                    start_tick=tick,
                    end_tick=None,
                    cycles=None,
                    gen=None,
                    save=0,
                    borrowers=0,
                )
                calls.append(current)
            require(pc == seqs[gate][index], f"{mode}: {gate} marker order")
            if pc in protect_index:
                current["gen"] = sn
            index += 1
            if index == len(seqs[gate]):
                delta, rem = divmod(tick - current["start_tick"], 500)
                require(not rem and delta >= 0, f"{mode}: bad window")
                current.update(end_tick=tick, cycles=delta)
                gate = None
        elif kind in ("SAVE", "borrower"):
            require(
                mode != "sw"
                and gate in FUNCTIONS
                and body[gate][0] <= pc < body[gate][1]
                and r["bank"] == "G",
                f"{mode}: unexpected retired loan {r}",
            )
            if kind == "SAVE":
                owner = num(r["owner"])
                require(
                    owner > sn and sn not in saves and owner not in borrowers,
                    f"{mode}: duplicate SAVE/owner {sn}",
                )
                saves[sn] = (
                    tick,
                    owner,
                    pc,
                    current["gen"],
                    gate,
                    count[gate],
                )
                borrowers[owner] = False
                current["save"] += 1
            else:
                require(
                    sn in borrowers and not borrowers[sn],
                    f"{mode}: unmatched retirement {r}",
                )
                borrowers[sn] = (tick, pc, current["gen"])
                current["borrowers"] += 1
        elif kind == "LOAD":
            require(
                mode != "sw" and r["bank"] == "G" and sn not in loads,
                f"{mode}: bad LOAD {r}",
            )
            loads[sn] = (tick, num(r["owner"]), pc)
        else:
            raise ValueError(f"{mode}: unknown event {kind}")
    require(
        gate is None and sequence == gold and len(boundaries) == 8,
        f"{mode}: different QEMU calls/visits",
    )
    require(
        sum(c["borrowers"] for c in calls)
        == sum(bool(x) for x in borrowers.values()),
        "Owner count mismatch",
    )
    for sn, (tick, owner, pc, gen, func, ordinal) in saves.items():
        if borrowers[owner]:
            t, p, g = borrowers[owner]
            require(
                t >= tick and pc == p and gen == g,
                f"{mode}: retired borrower mismatch {owner}",
            )
    total, rem = divmod(boundaries[-1][0] - boundaries[0][0], 500)
    require(not rem and total > 0, "Bad ROI duration")
    blocks = []
    for mb, ((lo, _), (hi, _)) in enumerate(zip(boundaries, boundaries[1:])):
        n, rem = divmod(hi - lo, 500)
        require(n > 0 and not rem, "Bad macroblock duration")
        g = {
            f: sum(
                c["cycles"]
                for c in calls
                if c["mb"] == mb and c["function"] == f
            )
            for f in FUNCTIONS
        }
        outside = n - sum(g.values())
        require(outside >= 0, "Overlapping windows")
        blocks.append(
            dict(
                mode=mode,
                mb=mb,
                start_tick=lo,
                end_tick=hi,
                cycles=n,
                setup_cycles=g["setup"],
                chroma_cycles=g["chroma"],
                outside_cycles=outside,
            )
        )
    require(
        total == sum(x["cycles"] for x in blocks),
        "Macroblock cycle reconciliation",
    )
    return Timing(
        calls,
        blocks,
        events,
        saves,
        loads,
        total,
        boundaries[0],
        boundaries[-1],
    )


@dataclass
class Lifetime:
    origin_sn: int
    origin_phase: str
    function: str
    call: int
    gen: int
    bank: str
    arch: int
    slot: int
    tick: int
    terminal: str = ""
    terminal_sn: int | None = None
    terminal_tick: int | None = None
    terminal_phase: str = ""

    def identity(self):
        return (
            self.function,
            self.call,
            self.gen,
            self.bank,
            self.arch,
            self.slot,
        )


def provenance(batch, mode, timing):
    case = batch / mode
    mode_k = MODES[mode]
    path = case / "m5out/provenance.csv"
    points = doc(case / "markers.json")
    ctx = Path(json.loads((case / "command.json").read_text())[-3])
    # The actual slot VA is checked independently of the software table.
    from elftools.elf.elffile import ELFFile

    with ctx.open("rb") as f:
        syms = (
            ELFFile(f)
            .get_section_by_name(".symtab")
            .get_symbol_by_name("__dasics_context_base")
        )
        require(
            len(syms) == 1, f"{mode}: trusted context address is ambiguous"
        )
        base = syms[0]["st_value"]
    by_gen = {}
    values = {}
    live = {}
    roi_saves = set()
    roi_loads = set()
    trows = {c["gen"]: c for c in timing.calls if c["gen"] is not None}
    before = set()
    after = set()
    snap_begin = set()
    snap_end = set()
    seen_begin = seen_end = False
    source_counts = Counter()
    per_origin = defaultdict(Counter)
    g_registers = {8, 9, *range(18, 28)}

    def identity(r):
        return (
            r["function"],
            num(r["call"]),
            num(r["generation"]),
            r["bank"],
            num(r["arch"]),
            num(r["slot"]),
        )

    with path.open() as stream:
        for r in csv.DictReader(stream):
            ev = r["event"]
            phase = r["phase"]
            tid = num(r["tid"])
            require(tid == 0, f"{mode}: unexpected thread {tid}")
            if ev == "begin" or ev == "end":
                mark = (num(r["tick"]), num(r["sn"]))
                require(
                    mark == (timing.begin if ev == "begin" else timing.end),
                    f"{mode}: unmatched {ev} {mark}",
                )
                if ev == "begin":
                    require(not seen_begin, f"{mode}: duplicate begin")
                    before = set(live.values())
                    seen_begin = True
                else:
                    require(
                        seen_begin and not seen_end, f"{mode}: unmatched end"
                    )
                    after = set(live.values())
                    seen_end = True
                continue
            if ev in ("gate", "gate_ret", "leave"):
                continue
            if ev == "protect":
                g = num(r["generation"])
                f = r["function"]
                n = num(r["call"])
                require(
                    g == num(r["sn"])
                    and g not in by_gen
                    and f in FUNCTIONS
                    and num(r["pc"]) == points[f + "_proreg_g"],
                    f"{mode}: invalid protection generation {r}",
                )
                by_gen[g] = (f, n)
                if phase == "roi":
                    require(
                        g in trows and trows[g]["function"] == f,
                        f"{mode}: wrong origin generation {r}",
                    )
                    trows[g]["whole_program_call"] = n
                continue
            require(
                ev in ("save", "load", "overwrite", "live_begin", "live_end"),
                f"{mode}: unexpected provenance event {ev}",
            )
            ident = identity(r)
            f, occ, gen, bank, arch, slot = ident
            require(
                by_gen.get(gen) == (f, occ)
                and bank == "G"
                and arch in g_registers
                and slot == base + 8 * (arch - 1),
                f"{mode}: wrong frame slot/generation {r}",
            )
            birth = num(r["origin_sn"])
            k = (tid, bank, arch, slot)
            if ev == "save":
                s = num(r["sn"])
                tick = num(r["tick"])
                require(
                    s == birth
                    and s not in values
                    and k not in live
                    and phase == r["origin_phase"],
                    f"{mode}: reused active backup at SAVE {r}",
                )
                v = Lifetime(s, phase, f, occ, gen, bank, arch, slot, tick)
                values[s] = v
                live[k] = s
                per_origin[gen]["saves"] += 1
                if mode_k is not None and mode_k >= 0:
                    require(
                        per_origin[gen]["saves"] <= mode_k,
                        f"{mode} generation {gen}: quota exceeded by save {s}",
                    )
                if phase == "roi":
                    require(
                        s in timing.saves
                        and timing.saves[s][:5]
                        == (tick, num(r["owner"]), num(r["pc"]), gen, f),
                        f"{mode}: retiring SAVE trace mismatch {r}",
                    )
                    roi_saves.add(s)
                    source_counts[f, "save"] += 1
                continue
            require(
                birth in values
                and live.get(k) == birth
                and ident == values[birth].identity()
                and r["origin_phase"] == values[birth].origin_phase,
                f"{mode}: missing, stale or misattributed backup {r}",
            )
            v = values[birth]
            if ev in ("live_begin", "live_end"):
                snap = snap_begin if ev == "live_begin" else snap_end
                require(
                    birth not in snap,
                    f"{mode}: duplicate snapshot {ev}: {birth}",
                )
                snap.add(birth)
                continue
            require(not v.terminal, f"{mode}: resolving ended backup {birth}")
            s = num(r["sn"])
            tick = num(r["tick"])
            require(
                s > birth and tick >= v.tick,
                f"{mode}: invalid version chronology {r}",
            )
            v.terminal = ev
            v.terminal_sn = s
            v.terminal_tick = tick
            v.terminal_phase = phase
            del live[k]
            if phase == "roi":
                if ev == "load":
                    require(
                        s not in roi_loads
                        and timing.loads.get(s)
                        == (tick, num(r["owner"]), num(r["pc"])),
                        f"{mode}: LOAD provenance / ROI retirement mismatch {r}",
                    )
                    roi_loads.add(s)
                    source_counts[f, "load"] += 1
                    per_origin[gen]["load_in_roi"] += 1
                else:
                    per_origin[gen]["overwritten_in_roi"] += 1
    require(
        seen_begin and seen_end and before == snap_begin and after == snap_end,
        f"{mode}: boundary snapshots disagree with replayed backup map",
    )
    require(
        roi_saves == timing.saves.keys() and roi_loads == timing.loads.keys(),
        f"{mode}: raw retired prefix coverage differs",
    )
    if mode != "sw":
        require(
            set(trows) <= set(by_gen)
            and all(c.get("whole_program_call") for c in trows.values()),
            f"{mode}: unresolved ROI invocation",
        )
    crossing = []
    for f in FUNCTIONS:
        inbound = {sn for sn in before if values[sn].function == f}
        same = {sn for sn in roi_saves if values[sn].function == f}
        for bucket, cohort in (("carry_in", inbound), ("saved_in_roi", same)):
            consumed = sum(
                values[sn].terminal == "load"
                and values[sn].terminal_phase == "roi"
                for sn in cohort
            )
            overwritten = sum(
                values[sn].terminal == "overwrite"
                and values[sn].terminal_phase == "roi"
                for sn in cohort
            )
            pending = sum(sn in after for sn in cohort)
            require(
                len(cohort) == consumed + overwritten + pending,
                f"{mode}/{f}/{bucket}: unresolved backup balance",
            )
            crossing.append(
                dict(
                    mode=mode,
                    function=f,
                    cohort=bucket,
                    values=len(cohort),
                    restored_in_roi=consumed,
                    overwritten_in_roi=overwritten,
                    still_live_at_end=pending,
                )
            )
        restored = sum(
            r["restored_in_roi"] for r in crossing if r["function"] == f
        )
        require(
            restored == source_counts[f, "load"],
            f"{mode}/{f}: recovered LOAD count not reconciled",
        )
    version_rows = []
    for sn in sorted(before | roi_saves):
        v = values[sn]
        version_rows.append(
            dict(
                mode=mode,
                origin_function=v.function,
                origin_global_call=v.call,
                generation=v.gen,
                bank=v.bank,
                architectural_reg=v.arch,
                slot=hex(v.slot),
                origin_save_sn=sn,
                origin_tick=v.tick,
                origin_phase=v.origin_phase,
                outcome_at_end=("live" if sn in after else v.terminal),
                terminal_sn=("" if sn in after else v.terminal_sn),
                terminal_tick=("" if sn in after else v.terminal_tick),
            )
        )
    for c in timing.calls:
        g = c["gen"]
        c["loads_returned_in_roi"] = per_origin[g]["load_in_roi"]
        c["overwritten_in_roi"] = per_origin[g]["overwritten_in_roi"]
        c["live_at_end"] = sum(values[sn].gen == g for sn in after)
        if g is not None:
            require(
                per_origin[g]["saves"] == c["save"],
                f"{mode}: per-call SAVE count mismatch",
            )
    return source_counts, crossing, version_rows


def verify_baseline(batch, prior, mode, t):
    other = "sw" if mode == "sw" else "immediate"
    expected = rows(prior / other / "m5out/roi-retire.csv")

    def sig(es):
        return [tuple(e[k] for k in FULL_FIELDS) for e in es]

    require(
        sig(expected) == sig(t.events),
        f"{mode}: baseline retirement identity/timing changed",
    )
    reference = next(
        r for r in rows(prior / "heldout-cycles.csv") if r["mode"] == other
    )
    require(
        t.cycles == int(reference["cycles"])
        and len(t.saves) == int(reference["retired_save"])
        and len(t.loads) == int(reference["retired_load"]),
        f"{mode}: different archived totals",
    )
    original = next(
        r
        for r in rows(prior / "heldout-functions.csv")
        if r["mode"] == other and r["function"] == "setup"
    )
    require(
        sum(c["cycles"] for c in t.calls if c["function"] == "setup")
        == int(original["gate_cycles"]),
        f"{mode}: setup timing mismatch",
    )
    return dict(
        mode=mode,
        original=other,
        events_identical=len(expected),
        cycles=t.cycles,
        saves=len(t.saves),
        borrowers=sum(c["borrowers"] for c in t.calls),
        loads=len(t.loads),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--batch", type=Path, required=True)
    p.add_argument(
        "--reference",
        type=Path,
        default=os.environ.get("DASICS_HELDOUT_BATCH"),
        help="Completed five-policy Foreman batch used to prepare these guests",
    )
    p.add_argument(
        "--output-dir",
        type=Path,
        help="Directory for reconstructed CSVs (default: batch)",
    )
    p.add_argument("--baselines", action="store_true")
    args = p.parse_args()
    batch = args.batch.resolve()
    prior = args.reference or Path(doc(batch / "sources.json")["prior"])
    ref, gold = ref_inputs(batch, prior)
    output = args.output_dir or batch
    output.mkdir(parents=True, exist_ok=True)
    baseline = []
    summary = []
    calls = []
    blocks = []
    boundary = []
    versions = []
    quota_rows = []
    from verify_quota import verify_case

    modes = ("sw", "unlimited") if args.baselines else tuple(MODES)
    quota_summary = []
    for mode in modes:
        t = timing(batch, prior, ref, gold, mode)
        counts, crossing, vs = provenance(batch, mode, t)
        stats, per_gen = verify_case(
            batch / mode,
            -1 if mode == "sw" else MODES[mode],
            software=mode == "sw",
        )
        if mode in ("sw", "unlimited"):
            verify = verify_baseline(batch, prior, mode, t)
            for f in FUNCTIONS:
                verify[f + "_saves"] = counts[f, "save"]
                verify[f + "_loads"] = counts[f, "load"]
            baseline.append(verify)
        if args.baselines:
            continue
        quota_rows.extend(per_gen)
        quota_summary.append(stats)
        row = dict(mode=mode, cycles=t.cycles)
        for f in FUNCTIONS:
            roi_generations = [
                v
                for v in per_gen
                if v["phase"] == "roi" and v["function"] == f
            ]
            row[f + "_eligible_cap_hits"] = sum(
                v["blocked"] > 0 for v in roi_generations
            )
            row[f + "_max_charge_in_call"] = max(
                (v["charge"] for v in roi_generations), default=0
            )
            row[f + "_calls"] = sum(c["function"] == f for c in t.calls)
            row[f + "_gate_cycles"] = sum(
                c["cycles"] for c in t.calls if c["function"] == f
            )
            row[f + "_save"] = counts[f, "save"]
            row[f + "_load"] = counts[f, "load"]
        row.update(
            saves=len(t.saves),
            borrowers=sum(c["borrowers"] for c in t.calls),
            loads=len(t.loads),
            outside_gate_cycles=t.cycles
            - row["setup_gate_cycles"]
            - row["chroma_gate_cycles"],
        )
        require(
            row["saves"] == row["setup_save"] + row["chroma_save"]
            and row["loads"] == row["setup_load"] + row["chroma_load"]
            and all(c["borrowers"] <= c["save"] for c in t.calls)
            and sum(c["save"] for c in t.calls) == row["saves"],
            f"{mode}: native retirements and attributed totals differ",
        )
        row["saves_without_retired_owner"] = row["saves"] - row["borrowers"]
        row["saved_vs_sw"] = summary[0]["cycles"] - t.cycles if summary else 0
        row["pct_vs_sw"] = (
            100
            * row["saved_vs_sw"]
            / (summary[0]["cycles"] if summary else t.cycles)
        )
        row["saved_vs_prev"] = (
            summary[-1]["cycles"] - t.cycles
            if mode not in ("sw", "k0")
            else ""
        )
        row["pct_vs_prev"] = (
            100 * row["saved_vs_prev"] / summary[-1]["cycles"]
            if row["saved_vs_prev"] != ""
            else ""
        )
        summary.append(row)
        calls.extend(t.calls)
        blocks.extend(t.blocks)
        boundary.extend(crossing)
        versions.extend(vs)
    table(output / "baseline-checks.csv", baseline)
    if args.baselines:
        for x in baseline:
            print(x)
        return
    outputs = [
        ("budget-summary.csv", summary),
        ("budget-calls.csv", calls),
        ("budget-macroblocks.csv", blocks),
        ("budget-backup-cohorts.csv", boundary),
        ("budget-backup-versions.csv", versions),
        ("budget-generations.csv", quota_rows),
        ("quota-audit.csv", quota_summary),
    ]
    # Software gates have no protection generations; include optional columns when present.
    for name, rr in outputs:
        fields = list(dict.fromkeys(k for row in rr for k in row))
        table(output / name, rr, fields)
    for row in summary:
        print(
            row["mode"],
            row["cycles"],
            row["setup_save"],
            row["setup_load"],
            row["chroma_save"],
            row["chroma_load"],
            row["saved_vs_sw"],
            row["saved_vs_prev"],
        )


if __name__ == "__main__":
    main()
