# SPDX-License-Identifier: BSD-3-Clause

"""Combine the verified per-call results using the gate-to-exit boundary."""

import argparse
import csv
from pathlib import Path

MODES = ("sw", "k0", "k1", "k2", "k4", "unlimited")


def read_csv(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def summarize(name, records, window, saves, loads, published):
    by_mode = {r["mode"]: r for r in records}
    if set(by_mode) != set(MODES) or len(records) != len(MODES):
        raise ValueError(f"{name}: expected exactly one row for each budget")
    sw_cycles = int(by_mode["sw"]["gate_to_exit_cycles"])
    previous = None
    for mode in MODES:
        row = by_mode[mode]
        cycles = int(row["gate_to_exit_cycles"])
        saved = sw_cycles - cycles
        save_count = int(row[saves])
        load_count = int(row[loads])
        if int(row[published]) != saved:
            raise ValueError(f"{name}/{mode}: inconsistent software delta")
        if mode in ("sw", "k0") and (save_count or load_count):
            raise ValueError(f"{name}/{mode}: unexpected SAVE or LOAD")
        if mode in ("k1", "k2", "k4") and save_count > int(mode[1:]):
            raise ValueError(f"{name}/{mode}: retired SAVE exceeds budget")
        yield {
            "workload": name,
            "mode": mode,
            "gate_window_cycles": int(row[window]),
            "gate_to_checked_exit_cycles": cycles,
            "retired_save": save_count,
            "retired_load": load_count,
            "saved_vs_sw": saved,
            "pct_vs_sw": 100 * saved / sw_cycles,
            "saved_vs_previous": "" if previous is None else previous - cycles,
        }
        if mode != "sw":
            previous = cycles


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    rows = []
    sort = read_csv(args.batch / "mainsort/results.csv")
    for workload in ("input.program 5", "dryer.jpg 2"):
        rows.extend(
            summarize(
                "mainSort " + workload,
                [r for r in sort if r["input"] == workload],
                "gate_cycles",
                "save_retired",
                "load_retired",
                "exit_saved_vs_sw",
            )
        )
    rows.extend(
        summarize(
            "find_distortion",
            read_csv(args.batch / "dist/comparison.csv"),
            "window_cycles",
            "retired_save",
            "retired_load",
            "saved_vs_sw",
        )
    )
    output = args.output or (args.batch / "extra-summary.csv")
    with output.open("w", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=rows[0], lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} verified rows in {output}")


if __name__ == "__main__":
    main()
