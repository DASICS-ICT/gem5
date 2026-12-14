# SPDX-License-Identifier: BSD-3-Clause
"""Compare integer- and floating-point counters for complete SE runs."""

import csv
import json
import sys
from collections import (
    Counter,
    defaultdict,
)
from pathlib import Path

base = Path(__file__).resolve().parent
root = base / "results" / sys.argv[1]
data = list(csv.DictReader((root / "measurements.csv").open()))
out = []
checks = defaultdict(set)
for row in data:
    w, v = row["workload"], row["version"]
    d = base / "primary" / v / w
    m = json.loads((d / "manifest.json").read_text())
    stats = {}
    for line in (d / "m5out/stats.txt").read_text().splitlines():
        words = line.split()
        if len(words) > 1 and words[1].isdigit():
            stats[words[0]] = int(words[1])
    fp = {
        k.split("::")[-1]: n
        for k, n in stats.items()
        if k.startswith("system.cpu.commit.committedInstType_0::Float")
    }
    env = m["xk_env"]
    expected = int(env["XK_X"])
    policy = Counter()
    with (d / "xk.csv").open() as stream:
        next(stream)
        for e in csv.DictReader(stream):
            if e["event"] in ("try", "deny"):
                orig, effective = divmod(int(e["aux"]), 256)
                assert effective == (expected if e["bank"] == "G" else 0)
                policy[e["bank"], orig, effective] += 1
    checks[w].add(
        tuple(
            (k, fp.get(k, 0))
            for k in (
                "FloatAdd",
                "FloatMult",
                "FloatMultAcc",
                "FloatDiv",
                "FloatSqrt",
            )
        )
    )
    if w in ("lbm", "milc", "gromacs", "zeusmp"):
        assert (
            sum(
                fp.get(k, 0)
                for k in (
                    "FloatAdd",
                    "FloatMult",
                    "FloatMultAcc",
                    "FloatDiv",
                    "FloatSqrt",
                )
            )
            > 0
        )
    out.append(
        dict(
            workload=w,
            version=v,
            simInsts=stats["simInsts"],
            cycles=stats["simTicks"] // 500,
            fullRegistersEvents=stats.get(
                "system.cpu.rename.fullRegistersEvents", 0
            ),
            SQFullEvents=stats.get("system.cpu.rename.SQFullEvents", 0),
            rename_blocked_cycles=stats.get(
                "system.cpu.rename.status::Blocked", 0
            ),
            profile=" ".join(
                f"{b}:{o}->{t}={n}" for (b, o, t), n in sorted(policy.items())
            ),
            **{
                k: fp.get(k, 0)
                for k in (
                    "FloatAdd",
                    "FloatCmp",
                    "FloatCvt",
                    "FloatMult",
                    "FloatMultAcc",
                    "FloatDiv",
                    "FloatMisc",
                    "FloatSqrt",
                    "FloatMemRead",
                    "FloatMemWrite",
                )
            },
            **{
                k: row[k]
                for k in (
                    "gate",
                    "roi",
                    "G_reserve",
                    "G_charge",
                    "G_retire",
                    "F_reserve",
                    "F_charge",
                    "F_retire",
                    "F_load",
                    "F_keep",
                    "F_send",
                    "F_committed_wb_early",
                )
            },
        )
    )
for w in checks:
    print(w, "dynamic FP arithmetic count vectors", len(checks[w]))
with (root / "whole-run-counters.csv").open("x") as f:
    writer = csv.DictWriter(f, fieldnames=out[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(out)
