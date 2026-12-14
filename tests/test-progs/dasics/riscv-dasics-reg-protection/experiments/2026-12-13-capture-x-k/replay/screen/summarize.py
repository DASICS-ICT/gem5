# SPDX-License-Identifier: BSD-3-Clause
"""Summarize bounded *unprotected* prefixes. Blank minima are censored."""

import csv
import json
from collections import defaultdict
from pathlib import Path

root = Path(__file__).resolve().parent
targets = {
    "gromacs": "inl1130_",
    "hmmer": "P7Viterbi",
    "mcf": "primal_bea_mpp",
    "lbm": "LBM_performStreamCollide",
    "milc": "reunit_su3",
    "zeusmp": "avisc_",
}
rows = []
for name, sym in targets.items():
    d = root / "native" / (name + "-01")
    assert (root / (name + ".exit")).read_text().strip() == "0"
    meta = json.loads((d / "observation.json").read_text())
    assert meta["cfg"] == [96, 128, 160, 1]
    command = json.loads((d / "command.json").read_text())
    assert (
        meta["end_tick"] == command["monitor_limit"]
        or "last active thread context" in meta["stop_cause"]
    )
    with (d / "pressure-pcs.csv").open() as fp:
        points = list(csv.DictReader(fp))
    print(name, meta["events_by_bank"])
    for bank, label in [("0", "G"), ("1", "F")]:
        part = [r for r in points if r["bank"] == bank]
        focus = [r for r in part if r["symbol"] == sym]

        def low(items):
            return min(
                (
                    int(p["min_free_after"])
                    for p in items
                    if p["min_free_after"]
                ),
                default=None,
            )

        rejected = defaultdict(int)
        for r in part:
            rejected[r["symbol"]] += int(r["retired_rejected"])
        note = " ".join(f"{k}={v}" for k, v in rejected.items() if v)
        rows.append(
            dict(
                workload=name,
                target=sym,
                end_tick=meta["end_tick"],
                stop=meta["stop_cause"],
                bank=label,
                pressure_events=sum(int(r["rejects"]) for r in part),
                retired_rejections=sum(rejected.values()),
                symbols=note,
                min_free_after_le_12=low(part),
                target_observed_pcs=len(focus),
                target_min_free_after_le_12=low(focus),
            )
        )
with (root / "summary.csv").open("x") as stream:
    w = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
