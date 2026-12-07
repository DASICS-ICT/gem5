# SPDX-License-Identifier: BSD-3-Clause
"""Decompose each measured call at entry to and return from the real function."""

import argparse
import configparser
import csv
import gzip
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BODY = {
    "dct": "b_h264_dct",
    "dist": "b_h264_dist",
    "huff-program": "b_huff",
    "huff-dryer": "b_huff",
    "strtok": "b_strtok",
}
POLICIES = ["sw", "off", *map(str, range(9))]
EVENT = re.compile(r"^\s*(\d+): .*?retired pc=(0x[\da-fA-F]+)\b")


def targets(case, benchmark, policy):
    if benchmark == "strtok":
        gate = "sw" if policy == "sw" else "hw"
        return json.loads((case / gate / "result.json").read_text())["targets"]
    command = json.loads((case / "command.json").read_text())
    pairs = (
        command[i + 1].split("=")
        for i, opt in enumerate(command)
        if opt == "--retired-pc"
    )
    return {name: int(pc, 0) for name, pc in pairs}


def phases(benchmark, policy):
    case = ROOT / benchmark / policy
    result = json.loads((case / "result.json").read_text())
    assert result["status"] == "PASS"
    if benchmark == "strtok":
        stream = gzip.open(case / "windows.csv.gz", "rt")
    else:
        stream = (case / "windows.csv").open()
    with stream:
        windows = list(csv.DictReader(stream))
    pcs = targets(case, benchmark, policy)
    body, ret = int(pcs[BODY[benchmark]]), int(pcs["gate_return"])
    actual = []
    with (case / "m5out/retire.log").open() as trace:
        for line in trace:
            m = EVENT.match(line)
            if m and (pc := int(m[2], 16)) in (body, ret):
                actual.append((pc, int(m[1])))
    cpu = configparser.ConfigParser(interpolation=None)
    cpu.read(case / "m5out/config.ini")
    period = cpu[cpu["system.cpu"]["clk_domain"]].getint("clock")
    n = result["calls"]
    assert period == 500 and len(windows) == n and len(actual) == 2 * n
    totals = [0, 0, 0]
    for i, w in enumerate(windows):
        body_pc, body_tick = actual[2 * i]
        return_pc, return_tick = actual[2 * i + 1]
        if (body_pc, return_pc) != (body, ret):
            raise ValueError(f"{case}: unordered body/return in call {i + 1}")
        ticks = [
            int(w["start_tick"]),
            body_tick,
            return_tick,
            int(w["end_tick"]),
        ]
        assert all(ticks[i + 1] >= ticks[i] for i in range(3))
        durations = [divmod(ticks[j + 1] - ticks[j], period) for j in range(3)]
        assert all(r == 0 for _, r in durations) and sum(
            v for v, _ in durations
        ) == int(w["cycles"])
        totals = [old + value for old, (value, _) in zip(totals, durations)]
    assert sum(totals) == result["gate_sum_cycles"]
    return (n, *totals)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--software-only", action="store_true")
    args = ap.parse_args()
    policies = ["sw"] if args.software_only else POLICIES
    report = []
    for benchmark in BODY:
        rows = {policy: phases(benchmark, policy) for policy in policies}
        n, sw_entry, sw_body, sw_exit = rows["sw"]
        sw_gate = sw_entry + sw_exit
        for policy, (count, entry, body, leave) in rows.items():
            assert count == n
            gate = entry + leave
            total = gate + body
            saved = sw_gate + sw_body - total
            report.append(
                dict(
                    workload=benchmark,
                    policy=policy,
                    calls=n,
                    entry_cycles=entry,
                    body_cycles=body,
                    return_cycles=leave,
                    gate_cycles=gate,
                    call_cycles=total,
                    entry_per_call=entry / n,
                    body_per_call=body / n,
                    return_per_call=leave / n,
                    gate_per_call=gate / n,
                    call_per_call=total / n,
                    gate_saved_vs_sw_per_call=(sw_gate - gate) / n,
                    body_saved_vs_sw_per_call=(sw_body - body) / n,
                    call_saved_vs_sw_per_call=saved / n,
                )
            )
            if policy == "sw":
                print(
                    f"{benchmark}: {count} calls; SW entry={entry/n:.4f}, return={leave/n:.4f}, gate={gate/n:.4f}, body={body/n:.4f}, call={total/n:.4f}"
                )
    out = ROOT / (
        "software-gate-phases.csv" if args.software_only else "gate-costs.csv"
    )
    with out.open("w", newline="") as stream:
        wr = csv.DictWriter(stream, fieldnames=report[0])
        wr.writeheader()
        wr.writerows(report)


if __name__ == "__main__":
    main()
