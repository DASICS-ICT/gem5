# SPDX-License-Identifier: BSD-3-Clause
"""Summarize the protected fallbackSort gate and its inlined body."""

import csv
import json
from pathlib import Path

from elftools.elf.elffile import ELFFile

top = Path(__file__).resolve().parent
modes = ("sw", "off", "0", "1", "adaptive")
reference = json.loads((top / "capture/verification.json").read_text())
assert reference["official_output_match"]
with (top / "build/hw.elf").open("rb") as f:
    table = ELFFile(f).get_section_by_name(".symtab")
    lo = table.get_symbol_by_name("b_fallback_sort")[0]["st_value"]
    hi = table.get_symbol_by_name("b_fallback_end")[0]["st_value"]
rows = []
for mode in modes:
    case = top / "runs" / mode
    record = json.loads((case / "result.json").read_text())
    owners = list(csv.DictReader((case / "committed-borrowers.csv").open()))
    counts = json.loads((case / "m5out/retired-pcs.json").read_text())
    assert counts["failure"] == 0 and counts["call"] == counts["returned"] == 1
    n = reference["first_call"]["nblock"]
    assert (
        f"fallbackSort verified n={n} verb=0"
        in (case / "work/stdout").read_text()
    )
    assert len(record["output_checks"]) == 3 and all(
        record["output_checks"].values()
    )
    record["exact_fallback_borrowers"] = sum(
        lo <= int(event["borrower_pc"], 0) < hi for event in owners
    )
    rows.append(record)
before = next(r for r in rows if r["policy"] == "off")
software = next(r for r in rows if r["policy"] == "sw")
cols = (
    "policy",
    "calls",
    "gate_sum_cycles",
    "gate_to_exit_cycles",
    "save_retired",
    "load_retired",
    "body_borrowers",
    "exact_fallback_borrowers",
    "waited_got_ordinary",
    "adaptive_decisions",
    "checked_exit_saved_vs_off",
    "checked_exit_saved_vs_software",
)
with (top / "comparison.csv").open("w", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
    writer.writeheader()
    for r in rows:
        r["checked_exit_saved_vs_off"] = (
            before["gate_to_exit_cycles"] - r["gate_to_exit_cycles"]
        )
        r["checked_exit_saved_vs_software"] = (
            software["gate_to_exit_cycles"] - r["gate_to_exit_cycles"]
        )
        writer.writerow(r)
print((top / "comparison.csv").read_text())
