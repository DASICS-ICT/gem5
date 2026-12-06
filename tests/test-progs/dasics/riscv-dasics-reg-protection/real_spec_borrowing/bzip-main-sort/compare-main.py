# SPDX-License-Identifier: BSD-3-Clause
import csv
import json
import re
import sys
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
from pathlib import Path

from elftools.elf.elffile import ELFFile

source = Path(__file__).resolve().parent
dataset = sys.argv[1] if len(sys.argv) > 1 else "program"
root = {"program": source, "dryer": source / "dryer"}[dataset]
native_results = root / "capture" / "after"
files = ("ptr.bin", "block.bin", "quadrant.bin", "ftab.bin", "budget.bin")
verification = json.loads((root / "capture" / "verification.json").read_text())
assert (
    verification["official_output_match"] and verification["status"] == "PASS"
)
qemu = {
    f: sha256((native_results / f).read_bytes()).hexdigest() for f in files
}
rows = {
    p: json.loads((root / "runs" / p / "raw-summary.json").read_text())
    for p in ("sw", "off", "on")
}
for mode, r in rows.items():
    stats = (
        (root / "runs" / mode / "m5out" / "stats.txt").read_text().splitlines()
    )
    whole = [
        int(row.split()[1])
        for row in stats
        if row.startswith("system.cpu.numCycles ")
    ]
    assert len(whole) == 1
    first_gate_tick = r["stats"]["sort_gate"]
    log = (root / "runs" / mode / "gem5.log").read_text()
    regex = r"Exiting @ tick ([0-9]+) because exiting with last active thread context\. Guest exit code: 0"
    ticks = re.findall(regex, log)
    assert len(ticks) == 1
    exit_tick = int(ticks[0])
    assert (exit_tick - first_gate_tick) % 500 == 0
    r["whole_program_cycles"] = whole[0]
    r["gate_to_guest_exit_cycles"] = (exit_tick - first_gate_tick) // 500
    r["gate_ret_to_guest_exit_cycles"] = (
        exit_tick - r["stats"]["gate_ret"]
    ) // 500
    for name in files:
        real = root / "runs" / mode / "work" / name
        if real.read_bytes() != (native_results / name).read_bytes():
            raise AssertionError((mode, name, real, native_results))
    assert r["checksums"] == qemu
    assert r["hotretire"] == rows["on"]["hotretire"]
r = rows["on"]
on = root / "runs" / "on" / "m5out"
borrow = list(csv.DictReader((on / "borrower-retire.csv").open()))
events = list(csv.DictReader((on / "prefix-events.csv").open()))
saves = {
    row["owner"]: row
    for row in events
    if row["kind"] == "SAVE" and row["stage"] == "retire"
}
snap = json.loads((on / "prefix-checkpoints.json").read_text())
assert snap and snap[-1]["events"] == len(events)
armed = json.loads((on / "prefix-armed.json").read_text())
assert armed["start_tick"] == 0
at = rows["on"]["stats"]


def phase(t):
    if t < at["sort_gate"]:
        return "before_gate"
    if t < at["b_main_sort"]:
        return "entry_gate"
    if t <= at["gate_return"]:
        return "real_body"
    if t <= at["gate_ret"]:
        return "return_gate"
    return "caller_after_return"


phases = Counter(
    (phase(int(row["tick"])), row["kind"], row["bank"], row["stage"])
    for row in events
)
with (source / "build" / "hw.elf").open("rb") as f:
    syms = ELFFile(f).get_section_by_name(".symtab")
    sec = {
        s["st_value"]: (s["st_value"] + s["st_size"], s.name)
        for s in syms.iter_symbols()
        if s["st_size"] > 0 and s["st_info"]["type"] == "STT_FUNC"
    }
    indexes = sorted(sec)


def which(v):
    ix = bisect_right(indexes, v) - 1
    return sec[indexes[ix]][1] if ix >= 0 and v < sec[indexes[ix]][0] else ""


with (root / "retired-borrowers.csv").open("w", newline="") as f:
    w = csv.writer(f)
    w.writerow(
        (
            "owner_sn",
            "save_sn",
            "pc",
            "function",
            "saved_bank",
            "saved_arch",
            "dest_arch",
            "retire_tick",
        )
    )
    for o in borrow:
        s = saves[o["sn"]]
        w.writerow(
            (
                o["sn"],
                s["sn"],
                o["pc"],
                which(int(o["pc"], 0)),
                o["bank"],
                s["arch"],
                o["dest"],
                o["tick"],
            )
        )
result = dict(
    input={"program": "input.program 5", "dryer": "dryer.jpg 2"}[dataset],
    section="original program start through first complete mainSort invocation",
    qemu_verified_byte_sizes={
        f: (native_results / f).stat().st_size for f in files
    },
    cycles={
        k: {m: v[k] for m, v in rows.items()}
        for k in (
            "gate_cycles",
            "body_cycles",
            "whole_program_cycles",
            "gate_to_guest_exit_cycles",
            "gate_ret_to_guest_exit_cycles",
        )
    },
    borrowing_saved=rows["off"]["gate_cycles"] - rows["on"]["gate_cycles"],
    protection_saved=rows["sw"]["gate_cycles"] - rows["on"]["gate_cycles"],
    borrowing_saved_through_exit=rows["off"]["gate_to_guest_exit_cycles"]
    - rows["on"]["gate_to_guest_exit_cycles"],
    protection_saved_through_exit=rows["sw"]["gate_to_guest_exit_cycles"]
    - rows["on"]["gate_to_guest_exit_cycles"],
    prefix_phase_counts={":".join(k): v for k, v in sorted(phases.items())},
    reloads_after_ret=[
        row
        for row in events
        if row["kind"] == "LOAD"
        and row["stage"] == "retire"
        and int(row["tick"]) >= at["gate_ret"]
    ],
    committed_save_without_retired_owner=len(
        set(saves) - {b["sn"] for b in borrow}
    ),
    prefix={
        k: r[k]
        for k in (
            "body_borrowers",
            "main_sort_borrowers",
            "committed_SAVE",
            "committed_LOAD",
            "injected_SAVE",
            "original_reject_pc",
            "ordinary_reject_pc",
            "hotretire",
            "real_borrower_pcs",
        )
    },
)
(root / "comparison.json").write_text(json.dumps(result, indent=2) + "\n")
print(json.dumps(result, indent=2))
