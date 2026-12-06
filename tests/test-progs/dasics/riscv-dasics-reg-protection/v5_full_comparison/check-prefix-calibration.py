# SPDX-License-Identifier: BSD-3-Clause
import csv
import gzip
import json
import re
import sys
from pathlib import Path

batch, reference = map(Path, sys.argv[1:])
for fp in (48, 160):
    out = batch / f"fp{fp}"
    ref = reference / f"fp{fp}/on/m5out"
    actual = [
        (
            int(r["tick"]),
            r["stage"],
            r["kind"],
            r["bank"],
            int(r["sn"]),
            int(r["owner"]),
        )
        for r in csv.DictReader((out / "prefix-events.csv").open())
    ]
    expected = []
    rx = re.compile(
        r"^(\d+): .*?: (PRF|FPR) (save|load)-(inject|retire) tid=\d+ sn=(\d+) owner=(\d+)"
    )
    with gzip.open(ref / "trace.gz", "rt") as stream:
        for line in stream:
            if m := rx.match(line):
                tick, bank, kind, stage, sn, owner = m.groups()
                expected.append(
                    (
                        int(tick),
                        stage,
                        kind.upper(),
                        "F" if bank == "FPR" else "G",
                        int(sn),
                        int(owner),
                    )
                )
    got = json.loads((out / "prefix-checkpoints.json").read_text())
    assert got[-1]["events"] == len(actual)
    assert got[-1]["cause"] == "semi:ADP_Stopped_ApplicationExit"
    assert len(actual) == len(expected) and sorted(expected) == sorted(
        actual
    ), (fp, expected, actual)
    assert len(actual) == (12 if fp == 48 else 0), (fp, actual)
    for key in ("system.cpu.numCycles", "simInsts", "simTicks"):
        rx_stat = re.compile(r"^" + re.escape(key) + r"\s+(\d+)", re.MULTILINE)
        before = rx_stat.findall((ref / "stats.txt").read_text())
        assert before and before == rx_stat.findall(
            (out / "stats.txt").read_text()
        )
    print(
        fp,
        len(actual),
        "events matched archived trace; cycles, instructions, ticks matched",
    )
