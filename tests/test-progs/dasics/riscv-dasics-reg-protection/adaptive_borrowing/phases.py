# SPDX-License-Identifier: BSD-3-Clause
"""Split real-function call windows at retired PCs, then reconcile the exit."""

import argparse
import configparser
import csv
import json
import re
from pathlib import Path

# The three guest wrappers use different names for the same gate transitions.
CASES = (
    ("setup", "setup", "gate_call", "gate_return"),
    ("chroma", "chroma", "jump", "return_gate"),
    ("fallback", "fallback/runs", "call", "returned"),
)
POLICIES = ("sw", "off", "0", "1", "adaptive")
PHASES = (
    "enter_to_dasicscall_cycles",
    "dasicscall_to_body_cycles",
    "body_to_return_gate_cycles",
    "return_gate_to_end_cycles",
)
RETIRED = re.compile(r"^\s*(\d+):.*?retired pc=(0x[\da-f]+) count=(\d+)")


def rename_full_events(stats):
    """An omitted stat produces an empty CSV field; a measured zero stays 0."""
    key = "system.cpu.rename.fullRegistersEvents"
    values = re.findall(r"^" + re.escape(key) + r"[ \t]+(\S+)", stats, re.M)
    if len(values) > 1:
        raise ValueError(f"Multiple statistics dumps contain {key}")
    return int(values[0]) if values else None


def phase_row(case, workload, policy, call_label, return_label):
    result = json.loads((case / "result.json").read_text())
    command = json.loads((case / "command.json").read_text())
    markers = dict(
        value.split("=", 1)
        for flag, value in zip(command, command[1:])
        if flag == "--retired-pc"
    )
    labels = ("start", call_label, "body", return_label, "end")
    pcs = [int(markers[name], 0) for name in labels]
    config = configparser.ConfigParser(interpolation=None)
    config.read(case / "m5out/config.ini")
    clock = config[config["system.cpu"]["clk_domain"]].getint("clock")

    events = []
    with (case / "m5out/retire.log").open() as stream:
        for line in stream:
            match = RETIRED.match(line)
            if match and int(match[2], 16) in pcs:
                events.append(
                    (int(match[1]), int(match[2], 16), int(match[3]))
                )

    def cycles(ticks):
        value, remainder = divmod(ticks, clock)
        if value < 0 or remainder:
            raise ValueError(f"{case}: invalid interval of {ticks} ticks")
        return value

    calls = result["calls"]
    if not calls or len(events) != calls * len(pcs):
        raise ValueError(f"{case}: incomplete retirement trace")
    with (case / "windows.csv").open() as stream:
        windows = list(csv.DictReader(stream))
    if len(windows) != calls:
        raise ValueError(f"{case}: inconsistent number of completed windows")

    totals = [0] * len(PHASES)
    first_tick = previous_end = events[0][0]
    outside = 0
    for index, window in enumerate(windows):
        start = index * len(pcs)
        group = events[start : start + len(pcs)]
        if [(pc, n) for _, pc, n in group] != [(pc, index + 1) for pc in pcs]:
            raise ValueError(
                f"{case}: unexpected marker order in call {index + 1}"
            )
        ticks = [tick for tick, _, _ in group]
        expected = [
            int(window[k]) for k in ("start_tick", "body_tick", "end_tick")
        ]
        if [ticks[0], ticks[2], ticks[-1]] != expected:
            raise ValueError(
                f"{case}: window markers differ in call {index + 1}"
            )
        outside += cycles(ticks[0] - previous_end)
        previous_end = ticks[-1]
        for i, (left, right) in enumerate(zip(ticks, ticks[1:])):
            totals[i] += cycles(right - left)

    checkpoints = json.loads(
        (case / "m5out/prefix-checkpoints.json").read_text()
    )
    exit_tick = checkpoints[-1]["tick"]
    outside += cycles(exit_tick - previous_end)
    elapsed = cycles(exit_tick - first_tick)
    if (
        first_tick != result["first_gate_tick"]
        or exit_tick != result["guest_exit_tick"]
        or sum(totals) != result["gate_sum_cycles"]
        or elapsed != result["gate_to_exit_cycles"]
        or sum(totals) + outside != elapsed
    ):
        raise ValueError(
            f"{case}: retirement intervals disagree with run totals"
        )

    return {
        "workload": workload,
        "policy": policy,
        "calls": calls,
        **dict(zip(PHASES, totals)),
        "outside_windows_cycles": outside,
        "gate_sum_cycles": sum(totals),
        "gate_to_exit_cycles": elapsed,
        "whole_program_rename_full_events": rename_full_events(
            (case / "m5out/stats.txt").read_text()
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "batch", type=Path, help="real-functions result directory"
    )
    parser.add_argument("output", type=Path, help="phase summary CSV")
    args = parser.parse_args()
    rows = [
        phase_row(args.batch / path / policy, name, policy, call, returned)
        for name, path, call, returned in CASES
        for policy in POLICIES
    ]
    with args.output.open("w", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=rows[0], lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
