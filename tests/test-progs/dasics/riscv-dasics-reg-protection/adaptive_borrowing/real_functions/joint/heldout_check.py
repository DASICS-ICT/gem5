# SPDX-License-Identifier: BSD-3-Clause
"""Check the held-out encoder state and compute retirement-to-retirement cycles."""

import argparse
import configparser
import csv
import json
import re
import statistics
from collections import Counter
from pathlib import Path

from check_gates import (
    BODIES,
    WORDS,
    csv_rows,
    require,
)
from elftools.elf.elffile import ELFFile

MODES = ("sw", "off", "immediate", "auto", "per-function")
UNIFORM = ("off", "immediate", "auto")
G_POLICY = {
    "immediate": {"setup": 0, "chroma": 0},
    "auto": {"setup": 14, "chroma": 14},
    "per-function": {"setup": 0, "chroma": 15},
}
BOUNDARY = "heldout_mb_boundary"


def read_json(path):
    return json.loads(path.read_text())


def write_table(path, rows, fields=None):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=fields or list(rows[0]), lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(rows)


def reference(batch):
    work = batch / "reference/work"
    meta = dict(
        line.split()
        for line in (work / "heldout-meta.txt").read_text().splitlines()
    )
    expect = {
        "frame": 2,
        "first_mb": 0,
        "next_mb": 7,
        "width": 176,
        "height": 144,
        "luma_bytes": 1792,
        "chroma_bytes": 896,
    }
    for key, value in expect.items():
        require(
            int(meta[key]) == value, f"Unexpected reference {key}: {meta[key]}"
        )
    v0, v1 = int(meta["begin_visit"]), int(meta["end_visit"])
    require(
        (v0, v1) == (199, 206), "Unexpected Foreman macroblock visit numbers"
    )
    bits, nbytes = int(meta["bitstream_bits"]), int(meta["bitstream_bytes"])
    require(
        bits > int(meta["header_bits"]) >= 0 and (bits + 7) // 8 == nbytes,
        "Incomplete reference slice bits",
    )
    data = (work / "heldout-output.bin").read_bytes()
    require(len(data) == 1792 + 896 + nbytes, "Invalid reference sample size")
    rows = csv_rows(batch / "reference/qemu-roi.csv")
    calls = [(int(r["visit"]), r["function"]) for r in rows]
    require(
        {f for _, f in calls} == set(BODIES)
        and all(v0 <= v < v1 for v, _ in calls),
        "Reference call sequence does not cover both functions inside the ROI",
    )
    return meta, data, calls


def gate_steps(mode):
    steps = ["gate"]
    if mode in G_POLICY:
        steps.append("regloan_cfg")
    if mode != "sw":
        steps.extend(("proreg_g", "proreg_f", "clr_g", "clr_f"))
    steps.extend(("dasicscall", "body", "return_gate"))
    if mode != "sw":
        steps.append("leave")
    return steps + ["gate_ret"]


def layout(batch, mode):
    declared = read_json(batch / mode / "markers.json")
    declared = {
        k: int(v, 0) if isinstance(v, str) else v for k, v in declared.items()
    }
    path = batch / "guest" / f"{mode}.elf"
    with path.open("rb") as stream:
        elf = ELFFile(stream)
        symbols = elf.get_section_by_name(".symtab")

        def symbol(name, tracked=False):
            entries = symbols.get_symbol_by_name(name) or []
            vals = {
                int(s["st_value"])
                for s in entries
                if s["st_shndx"] != "SHN_UNDEF"
            }
            require(
                len(vals) == 1, f"{path}: missing or ambiguous symbol {name}"
            )
            val = vals.pop()
            if tracked:
                require(
                    declared.get(name) == val,
                    f"{path}: {name} observer differs",
                )
            return val

        def word(pc):
            (file_offset,) = elf.address_offsets(pc, 4)
            stream.seek(file_offset)
            return int.from_bytes(stream.read(4), "little")

        trusted = (
            symbol("__dasics_trusted_start"),
            symbol("__dasics_trusted_end"),
        )
        boundary = symbol(BOUNDARY, True)
        require(
            trusted[0] <= boundary < trusted[1], f"{path}: boundary not in A"
        )
        paths, ranges = {}, {}
        for func in BODIES:
            lo, hi = symbol(f"__{func}_text_lo"), symbol(f"__{func}_text_hi")
            ranges[func] = lo, hi
            require(lo < hi, f"{path}: invalid {func} range")
            steps = []
            for step in gate_steps(mode):
                name = BODIES[func] if step == "body" else f"{func}_{step}"
                pc = symbol(name, True)
                lower, upper = (lo, hi) if step == "body" else trusted
                require(lower <= pc < upper, f"{path}: {name} outside domain")
                if step in WORDS:
                    require(
                        word(pc) == WORDS[step], f"{path}: malformed {name}"
                    )
                if step == "regloan_cfg":
                    expected = 0x0F00700B | (G_POLICY[mode][func] << 20)
                    require(word(pc) == expected, f"{path}: unexpected {name}")
                if step == "dasicscall":
                    require(
                        word(pc) & 0x707F == 0x100B
                        and pc + 4 == symbol(f"{func}_return_gate"),
                        f"{path}: wrong gate return PC",
                    )
                if not steps or steps[-1] != pc:
                    steps.append(pc)
            require(
                len(steps) == len(set(steps)),
                f"{path}: nonconsecutive marker alias",
            )
            paths[func] = steps
        require(
            set(paths["setup"]).isdisjoint(paths["chroma"]),
            "Gate markers overlap",
        )
        require(
            ranges["setup"][1] <= ranges["chroma"][0]
            or ranges["chroma"][1] <= ranges["setup"][0],
            "Protected code ranges overlap",
        )
    return boundary, paths, ranges


def platform(batch, mode):
    case = batch / mode
    cfg = configparser.ConfigParser(interpolation=None)
    with (case / "m5out/config.ini").open() as stream:
        cfg.read_file(stream)
    cpu = cfg["system.cpu"]
    keys = (
        "numThreads",
        "numROBEntries",
        "numPhysIntRegs",
        "numPhysFloatRegs",
        "dasicsNumBorrowCandidates",
    )
    require(
        [cpu.getint(k) for k in keys] == [1, 96, 128, 160, 31],
        "Unexpected v5_full resources",
    )
    require(
        cpu["type"] == "BaseO3CPU"
        and cpu.getboolean("dasicsSaveProbe") == (mode in G_POLICY),
        f"{mode}: wrong CPU/policy",
    )
    require(
        cfg["system.workload"].getboolean("dasics_init"),
        "DASICS initialization disabled",
    )
    require(
        Path(cfg["system.cpu.workload"]["executable"])
        == batch / "guest" / f"{mode}.elf",
        f"{mode}: wrong ELF",
    )
    period = cfg[cpu["clk_domain"]].getint("clock")
    require(period == 500, f"{mode}: wrong frequency")
    require(
        (case / "exit-code").read_text().strip() == "0"
        and len(
            re.findall(
                r"^Exiting @ tick \d+ because exiting with last active thread context\. Guest exit code: 0$",
                (case / "gem5.log").read_text(),
                re.M,
            )
        )
        == 1,
        f"{mode}: guest did not complete",
    )
    drop = {
        "dasicssaveprobe",
        "cmd",
        "executable",
        "cwd",
        "input",
        "output",
        "errout",
        "env",
    }
    core = {
        (s, k): v
        for s in cfg.sections()
        if s == "system.cpu"
        or s.startswith(("system.cpu.", "system.l2", "system.mem_ctrl"))
        for k, v in cfg[s].items()
        if k not in drop
    }
    return period, core


def parse_mode(batch, mode, gold):
    meta, expected, gold_calls = gold
    work = batch / mode / "work"
    actual_meta = dict(
        line.split()
        for line in (work / "heldout-meta.txt").read_text().splitlines()
    )
    require(
        actual_meta == meta
        and (work / "heldout-output.bin").read_bytes() == expected,
        f"{mode}: boundary, reconstruction or slice differs from QEMU",
    )
    period, core = platform(batch, mode)
    boundary, paths, ranges = layout(batch, mode)
    start = int(meta["begin_visit"])
    visit = start - 1
    gate = None
    idx = 0
    sequence, calls, boundaries = [], [], []
    saves = {}
    consumed = set()
    counts = Counter()
    events = csv_rows(batch / mode / "m5out/roi-retire.csv")
    require(
        events
        and events[0]["kind"] == "begin"
        and events[-1]["kind"] == "end",
        f"{mode}: incomplete ROI",
    )
    previous_sn = previous_tick = previous_pc = -1
    previous_kind = None
    for row in events:
        kind, bank = row["kind"], row["bank"]
        pc, tick, sn = int(row["pc"], 0), int(row["tick"]), int(row["sn"])
        require(
            tick >= previous_tick
            and (
                sn > previous_sn
                or (
                    sn == previous_sn
                    and tick == previous_tick
                    and pc == previous_pc
                    and previous_kind == "marker"
                    and kind == "borrower"
                )
            ),
            f"{mode}: invalid retirement order {row}",
        )
        previous_sn, previous_tick, previous_pc, previous_kind = (
            sn,
            tick,
            pc,
            kind,
        )
        if kind in ("begin", "mb", "end"):
            require(
                pc == boundary and gate is None,
                f"{mode}: macroblock boundary inside a call",
            )
            expected_kind = (
                "begin"
                if len(boundaries) == 0
                else "end" if len(boundaries) == 7 else "mb"
            )
            require(
                kind == expected_kind,
                f"{mode}: macroblock boundary has wrong role",
            )
            visit += 1
            boundaries.append(tick)
        elif kind == "marker":
            if gate is None:
                (gate,) = (f for f, path in paths.items() if path[0] == pc)
                idx = 0
                sequence.append((visit, gate))
                counts[gate] += 1
                current = dict(
                    mode=mode,
                    visit=visit,
                    macroblock=visit - start,
                    function=gate,
                    occurrence=counts[gate],
                    start_tick=tick,
                    end_tick=None,
                    cycles=None,
                    save=0,
                    borrowers=0,
                    load_inside_gate=0,
                )
                calls.append(current)
            require(
                pc == paths[gate][idx],
                f"{mode}: wrong {gate} gate sequence at {row}",
            )
            idx += 1
            if idx == len(paths[gate]):
                current["end_tick"] = tick
                elapsed, rem = divmod(tick - current["start_tick"], period)
                require(not rem, f"{mode}: nonintegral call duration")
                current["cycles"] = elapsed
                gate = None
        elif kind in ("SAVE", "borrower"):
            require(
                gate is not None
                and ranges[gate][0] <= pc < ranges[gate][1]
                and bank == "G"
                and mode in G_POLICY
                and G_POLICY[mode][gate] != 15,
                f"{mode}: unexpected {kind} at {row}",
            )
            if kind == "SAVE":
                owner = int(row["owner"])
                require(
                    owner > sn and owner not in saves,
                    f"{mode}: duplicate SAVE",
                )
                saves[owner] = dict(
                    mode=mode,
                    function=gate,
                    occurrence=counts[gate],
                    macroblock=visit - start,
                    pc=hex(pc),
                    bank=bank,
                    save_sn=sn,
                    save_tick=tick,
                    owner_sn=owner,
                    owner_tick=None,
                )
                current["save"] += 1
            else:
                require(
                    sn in saves and sn not in consumed,
                    f"{mode}: unpaired retired borrower",
                )
                rec = saves[sn]
                require(
                    rec["pc"] == hex(pc)
                    and rec["bank"] == bank
                    and rec["function"] == gate
                    and rec["occurrence"] == counts[gate]
                    and rec["save_tick"] <= tick,
                    f"{mode}: differing owner identity",
                )
                rec["owner_tick"] = tick
                consumed.add(sn)
                current["borrowers"] += 1
        elif kind == "LOAD":
            require(
                mode in G_POLICY and bank == "G",
                f"{mode}: unexpected LOAD at {row}",
            )
            counts["load"] += 1
            if gate:
                current["load_inside_gate"] += 1
        else:
            raise ValueError(f"{mode}: unexpected event {row}")
    require(
        visit == int(meta["end_visit"])
        and len(boundaries) == 8
        and gate is None
        and sequence == gold_calls,
        f"{mode}: macroblock or call order differs from QEMU",
    )
    deltas = []
    for a, b in zip(boundaries, boundaries[1:]):
        cyc, mod = divmod(b - a, period)
        require(not mod and cyc > 0, "Nonintegral macroblock interval")
        deltas.append(cyc)
    roi = sum(deltas)
    outside = roi - sum(c["cycles"] for c in calls)
    require(outside >= 0, f"{mode}: overlapping windows")
    perf = dict(
        mode=mode,
        cycles=roi,
        start_tick=boundaries[0],
        end_tick=boundaries[-1],
        period_ticks=period,
        outside_gate_cycles=outside,
        retired_save=len(saves),
        retired_borrowers=len(consumed),
        saves_without_retired_owner=len(saves) - len(consumed),
        retired_load=counts["load"],
    )
    return (
        perf,
        calls,
        list(saves.values()),
        [
            dict(
                mode=mode,
                frame=2,
                macroblock=i,
                start_tick=boundaries[i],
                end_tick=boundaries[i + 1],
                cycles=n,
            )
            for i, n in enumerate(deltas)
        ],
        core,
    )


def summarize(batch):
    gold = reference(batch)
    runs = {m: parse_mode(batch, m, gold) for m in MODES}
    cycles = {m: r[0]["cycles"] for m, r in runs.items()}
    best = min(UNIFORM, key=cycles.get)
    whole, functions, calls, owners, blocks = [], [], [], [], []
    for m, (roi, group, loan, macro, core) in runs.items():
        require(
            core == runs["sw"][4],
            f"{m}: model parameters differ from reference settings",
        )
        for other in ("sw", "off", "immediate", "auto"):
            name = "vs_" + other
            roi[name + "_saved"] = cycles[other] - cycles[m]
            roi[name + "_pct"] = 100 * roi[name + "_saved"] / cycles[other]
        roi["best_uniform"] = best
        roi["vs_best_uniform_saved"] = cycles[best] - cycles[m]
        roi["vs_best_uniform_pct"] = (
            100 * (cycles[best] - cycles[m]) / cycles[best]
        )
        whole.append(roi)
        calls.extend(group)
        owners.extend(loan)
        blocks.extend(macro)
        for f in BODIES:
            items = [c for c in group if c["function"] == f]
            vals = [c["cycles"] for c in items]
            functions.append(
                dict(
                    mode=m,
                    function=f,
                    calls=len(items),
                    gate_cycles=sum(vals),
                    mean_cycles=statistics.mean(vals),
                    min_cycles=min(vals),
                    max_cycles=max(vals),
                    retired_save=sum(c["save"] for c in items),
                    borrowers=sum(c["borrowers"] for c in items),
                    load_inside_gate=sum(c["load_inside_gate"] for c in items),
                )
            )
    for row in functions:
        for base in ("sw", "off", "immediate", "auto"):
            ref = next(
                x
                for x in functions
                if x["mode"] == base and x["function"] == row["function"]
            )
            row[f"vs_{base}_saved"] = ref["gate_cycles"] - row["gate_cycles"]
        row["vs_best_uniform_saved"] = row[f"vs_{best}_saved"]
    gate_cycles = Counter()
    for call in calls:
        gate_cycles[call["mode"], call["macroblock"]] += call["cycles"]
    per_function = runs["per-function"][3]
    block_deltas = []
    for baseline, selected in zip(runs[best][3], per_function, strict=True):
        mb = baseline["macroblock"]
        require(mb == selected["macroblock"], "Mismatched macroblock order")
        total = baseline["cycles"] - selected["cycles"]
        gates = gate_cycles[best, mb] - gate_cycles["per-function", mb]
        block_deltas.append(
            dict(
                macroblock=mb,
                roi_saved=total,
                gate_windows_saved=gates,
                outside_saved=total - gates,
            )
        )
    require(
        sum(row["outside_saved"] for row in block_deltas)
        == runs[best][0]["outside_gate_cycles"]
        - runs["per-function"][0]["outside_gate_cycles"],
        "Macroblock differences do not reconcile with the full ROI",
    )
    write_table(
        batch / "per-function-vs-uniform-macroblocks.csv", block_deltas
    )
    write_table(batch / "heldout-cycles.csv", whole)
    write_table(batch / "heldout-functions.csv", functions)
    write_table(batch / "heldout-windows.csv", calls)
    write_table(batch / "heldout-macroblocks.csv", blocks)
    write_table(
        batch / "heldout-borrowers.csv",
        owners,
        fields=(
            "mode",
            "function",
            "occurrence",
            "macroblock",
            "pc",
            "bank",
            "save_sn",
            "save_tick",
            "owner_sn",
            "owner_tick",
        ),
    )
    summary = dict(
        status="PASS",
        frame=2,
        start_macroblock=0,
        next_macroblock=7,
        qemu_calls=dict(Counter(f for _, f in gold[2])),
        bitstream_bits=int(gold[0]["bitstream_bits"]),
        fastest_uniform=best,
        per_function_saved_vs_uniform=cycles[best] - cycles["per-function"],
        cycles=cycles,
    )
    (batch / "heldout-summary.json").write_text(
        json.dumps(summary, indent=2) + "\n"
    )
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    summarize(parser.parse_args().batch.resolve())
