# SPDX-License-Identifier: BSD-3-Clause
"""Choose the first known retiring loan at a fixed PC in each selected call."""

import argparse
import csv
import json
from pathlib import Path

SPEC = {
    "setup": ("0xb8036", (1, 2, 3, 4), "setup-check.bin", 4),
    "chroma": ("0xb754c", (1, 86, 171, 256), "chroma-outputs.bin", 256),
}


def rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def targets(reference, group):
    pc, calls, _, total = SPEC[group]
    old = reference / group / "0"
    result = json.loads((old / "result.json").read_text())
    if (
        result["calls"] != total
        or not result["output_checks"]
        or not all(result["output_checks"].values())
    ):
        raise ValueError(f"{old}: unvalidated reference")
    eligible = {}
    for row in rows(old / "wait.csv"):
        if row["event"] == "save" and row["pc"] == pc:
            if (
                int(row["elapsed"])
                or int(row["free"])
                or row["owner_sn"] in eligible
            ):
                raise ValueError(f"Invalid fixed-zero reference: {row}")
            eligible[row["owner_sn"]] = int(row["tick"])
    windows = rows(old / "windows.csv")
    retired = rows(old / "committed-borrowers.csv")
    out = []
    for call in calls:
        candidates = [
            r
            for r in retired
            if int(r["call"] or 0) == call
            and r["borrower_pc"] == pc
            and r["target_function"] == "1"
            and r["bank"] == "G"
        ]
        if not candidates:
            raise ValueError(f"{group} call {call}: no committed candidate")
        picked = min(candidates, key=lambda r: eligible[r["owner_sn"]])
        first = eligible[picked["owner_sn"]]
        window = windows[call - 1]
        saved = int(picked["save_retire_tick"])
        owner = int(picked["owner_retire_tick"])
        if (
            not int(window["start_tick"])
            <= first
            <= saved
            <= owner
            <= int(window["end_tick"])
        ):
            raise ValueError((window, picked))
        out.append(
            dict(
                workload=group,
                call=call,
                pc=pc,
                owner_sn=picked["owner_sn"],
                first_eligible_tick=first,
                save_sn=picked["save_sn"],
                save_retire_tick=saved,
                owner_retire_tick=owner,
                bank=picked["bank"],
                dest=picked["destination"],
                saved_reg=picked["saved_reg"],
            )
        )
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "reference", type=Path, help="Completed real-functions run"
    )
    parser.add_argument("output", type=Path, help="Target CSV destination")
    args = parser.parse_args()
    out = [r for group in SPEC for r in targets(args.reference, group)]
    path = args.output
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=out[0].keys(), lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(out)
    print(path.read_text(), end="")
