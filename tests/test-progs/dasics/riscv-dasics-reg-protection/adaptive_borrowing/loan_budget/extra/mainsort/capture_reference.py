# SPDX-License-Identifier: BSD-3-Clause
"""Capture and verify the first natural mainSort of the full SPEC train job."""

import filecmp
import json

FILENAME, SIZE = "byoudoin.jpg", "5"
REGIONS = ("ptr", "block", "quadrant", "ftab", "budget")


def official_input(spec):
    inputs = spec / "data/train/input"
    if [FILENAME, SIZE] not in [
        line.split() for line in (inputs / "control").read_text().splitlines()
    ]:
        raise ValueError("Missing invocation in the official train control")
    return inputs / FILENAME


def verify_reference(spec, out):
    work = out / "work"
    output = work / (FILENAME + ".out")
    expected = spec / "data/train/output" / output.name
    if (work / (FILENAME + ".err")).stat().st_size or not filecmp.cmp(
        output, expected, shallow=False
    ):
        raise ValueError("Ordinary QEMU stderr or official output mismatch")
    call = json.loads((out / "call.json").read_text())
    if (call["guest"], call["occurrence"], call["argv"]) != (
        "401.bzip2",
        1,
        [FILENAME, SIZE],
    ):
        raise ValueError("Wrong first natural call")
    if set(call["regions"]) != set(REGIONS):
        raise ValueError("Incomplete natural-call reference")
    for name, region in call["regions"].items():
        for when in ("before", "after"):
            if (out / when / (name + ".bin")).stat().st_size != region[
                "nbytes"
            ]:
                raise ValueError(f"Incomplete {when} {name} reference")
    nblock = call["nblock"]
    if (out / "before/block.bin").read_bytes()[:nblock] != (
        out / "after/block.bin"
    ).read_bytes()[:nblock]:
        raise ValueError("Unexpected input block mutation")
    before, after = (
        int.from_bytes(
            (out / when / "budget.bin").read_bytes(), "little", signed=True
        )
        for when in ("before", "after")
    )
    return dict(
        status="PASS",
        official_output_match=True,
        ordinary_exit=0,
        output_bytes=output.stat().st_size,
        first_call=call,
        algorithm_budget_in=before,
        algorithm_budget_out=after,
    )
