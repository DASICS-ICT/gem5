# SPDX-License-Identifier: BSD-3-Clause
"""Summarize comparable gate windows and retirements on the four official calls."""

import csv
import json
import struct
from pathlib import Path

D = Path(__file__).resolve().parent
policies = ["sw", "off", "0", "1", "adaptive"]


def rows(p):
    with p.open() as f:
        return list(csv.DictReader(f))


gold = (D / "ref/work/setup-check.bin").read_bytes()
off = 0
calls = []
for i in range(4):
    mb, ls, ref, n, cx, cy, done, row = struct.unpack_from("<8i", gold, off)
    calls.append(
        dict(
            call=i + 1,
            mb=mb,
            list=ls,
            ref=ref,
            search_positions=n,
            center_x=cx,
            center_y=cy,
            done=done,
            fast_row=row,
        )
    )
    off += 32 + 41 * n * 4
assert off == len(gold)
r = {p: json.loads((D / p / "result.json").read_text()) for p in policies}
w = {p: rows(D / p / "windows.csv") for p in policies}
out = []
for p in policies:
    assert r[p]["calls"] == 4 and len(w[p]) == 4
    owner = rows(D / p / "committed-borrowers.csv")
    for i, item in enumerate(calls):
        group = [
            o
            for o in owner
            if o["call"] == str(i + 1) and o["in_B"] in ("1", "True")
        ]
        out.append(
            dict(
                **item,
                policy=p,
                cycles=w[p][i]["cycles"],
                saved_vs_off=int(w["off"][i]["cycles"])
                - int(w[p][i]["cycles"]),
                b_owners=len(group),
                direct_owners=sum(
                    o["target_function"] in ("1", "True") for o in group
                ),
            )
        )
with (D / "call-detail.csv").open("w") as f:
    c = csv.DictWriter(f, fieldnames=out[0])
    c.writeheader()
    c.writerows(out)
tab = []
for p in policies:
    d = r[p]
    tab.append(
        dict(
            policy=p,
            cycles=sum(int(z["cycles"]) for z in w[p]),
            through_exit=d["gate_to_exit_cycles"],
            saved_vs_off=r["off"]["gate_to_exit_cycles"]
            - d["gate_to_exit_cycles"],
            saved_vs_sw=r["sw"]["gate_to_exit_cycles"]
            - d["gate_to_exit_cycles"],
            retired_save=d["save_retired"],
            retired_load=d["load_retired"],
            owner=d["all_retired_borrowers"],
            b_owner=d["body_borrowers"],
            direct_owner=d["direct_borrowers"],
            wait_ordinary=d["waited_got_ordinary"],
        )
    )
with (D / "comparison.csv").open("w") as f:
    c = csv.DictWriter(f, fieldnames=tab[0])
    c.writeheader()
    c.writerows(tab)
print((D / "comparison.csv").read_text())
