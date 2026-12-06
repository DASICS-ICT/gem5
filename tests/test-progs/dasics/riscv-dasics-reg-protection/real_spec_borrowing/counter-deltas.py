# SPDX-License-Identifier: BSD-3-Clause
import csv
from pathlib import Path

dirs = {
    "bzip-program": "bzip-main-sort/runs",
    "bzip-dryer": "bzip-main-sort/dryer/runs",
    "h264-dct": "h264-dct",
    "h264-dist": "h264-dist",
}
keys = (
    "numCycles",
    "rename.fullRegistersEvents",
    "rename.status::Blocked",
    "rename.ROBFullEvents",
    "iew.lsqFullEvents",
    "commit.branchMispredicts",
    "fetchStats0.icacheStallCycles",
    "dcache.demandMisses::total",
    "icache.demandMisses::total",
    "commitStats0.numInsts",
    "commitStats0.numLoadInsts",
    "commitStats0.numStoreInsts",
)
rows = []
for case, loc in dirs.items():
    lookup = {}
    for policy in ("off", "on"):
        values = {}
        for line in (
            (Path(loc) / policy / "m5out/stats.txt").read_text().splitlines()
        ):
            f = line.split()
            if len(f) >= 2 and f[0].removeprefix("system.cpu.") in keys:
                values[f[0].removeprefix("system.cpu.")] = int(f[1])
        lookup[policy] = values
    for key in keys:
        a, b = (lookup[k].get(key, 0) for k in ("off", "on"))
        rows.append([case, key, a, b, b - a])
with open("counter-deltas.csv", "w", newline="") as out:
    w = csv.writer(out)
    w.writerow(["run", "counter", "off", "on", "on_minus_off"])
    w.writerows(rows)
