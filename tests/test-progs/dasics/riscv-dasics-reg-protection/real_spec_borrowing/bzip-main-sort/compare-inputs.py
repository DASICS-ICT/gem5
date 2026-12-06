# SPDX-License-Identifier: BSD-3-Clause
"""Collect both predeclared official inputs, including the cost of the return."""

import csv
import json
from pathlib import Path

src = Path(__file__).resolve().parent
out = []
for name, top in [("input.program 5", src), ("dryer.jpg 2", src / "dryer")]:
    rep = json.loads((top / "comparison.json").read_text())
    call = json.loads((top / "capture/call.json").read_text())
    assert json.loads((top / "capture/verification.json").read_text())[
        "official_output_match"
    ]
    stats = {}
    for mode in ["sw", "off", "on"]:
        txt = (top / "runs" / mode / "m5out/stats.txt").read_text()
        stats[mode] = {
            r[0]: r[1] for l in txt.splitlines() if len(r := l.split()) >= 2
        }
    row = dict(
        input=name,
        nblock=call["nblock"],
        correct_output_bytes=sum(rep["qemu_verified_byte_sizes"].values()),
        real_body_retired_borrowers=rep["prefix"]["body_borrowers"],
        exact_mainSort=rep["prefix"]["main_sort_borrowers"],
        save_injected=rep["prefix"]["injected_SAVE"],
        save_retired=rep["prefix"]["committed_SAVE"],
        load_retired=rep["prefix"]["committed_LOAD"],
    )
    for k in [
        "gate_cycles",
        "gate_to_guest_exit_cycles",
        "whole_program_cycles",
        "body_cycles",
    ]:
        for m, v in rep["cycles"][k].items():
            row[k + "_" + m] = v
    for k in [
        "borrowing_saved",
        "protection_saved",
        "borrowing_saved_through_exit",
        "protection_saved_through_exit",
    ]:
        row[k] = rep[k]
    for m in ("sw", "off", "on"):
        row["rename_full_events_" + m] = int(
            stats[m].get("system.cpu.rename.fullRegistersEvents", "0")
        )
        row["guest_instructions_" + m] = int(
            stats[m]["system.cpu.commitStats0.numInsts"]
        )
    assert row["guest_instructions_on"] == row["guest_instructions_off"]
    out.append(row)
with (src / "two-inputs.csv").open("w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0]))
    w.writeheader()
    w.writerows(out)
print(json.dumps(out, indent=2))
