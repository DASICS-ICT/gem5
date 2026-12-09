# SPDX-License-Identifier: BSD-3-Clause
"""Independently replay per-call SAVE chains and reconcile all mainSort budget rows."""

import configparser
import sys

from mainsort import (
    BUDGET,
    COMMON,
    DATA,
    HERE,
    read,
    require,
    rows,
    write_csv,
)

sys.path.insert(0, str(COMMON))
from check import inspect


def normalized(case):
    c = configparser.ConfigParser(interpolation=None)
    c.read(case / "m5out/config.ini")
    skip = {
        "dasicsintloanbudget",
        "dasicssaveprobe",
        "cwd",
        "input",
        "output",
        "errout",
        "cmd",
        "executable",
        "env",
    }
    return {
        (s, k): v
        for s in c.sections()
        for k, v in c[s].items()
        if k not in skip
    }


out = []
for dataset in DATA:
    identity = HERE / dataset / "sw"
    original = normalized(identity)
    for mode, limit in BUDGET.items():
        case = HERE / dataset / mode
        require(
            (case / "exit-code").read_text().strip() == "0",
            "earlier case failure",
        )
        normalized_case = normalized(case)
        mismatches = [
            k
            for k in set(normalized_case) | set(original)
            if original.get(k) != normalized_case.get(k)
        ]
        require(
            not mismatches, f"{case}: unexpected settings {mismatches[:8]}"
        )
        syms = read(
            HERE
            / "guest"
            / ("sw.markers.json" if mode == "sw" else "hw.markers.json")
        )
        # Both bank tags and register indexes/slot addresses are strict.
        other = inspect(case, mode, syms, syms["b_lo"], syms["b_hi"])
        actual = read(case / "validated.json")
        for x, y in [
            ("window_cycles", "gate_cycles"),
            ("gate_to_exit_cycles", "gate_to_exit_cycles"),
            ("retired_save", "save_retired"),
            ("retired_load", "load_retired"),
            ("retired_borrower", "retired_borrowers"),
        ]:
            require(
                actual[y] == other[x], f"{case}: validators disagree on {x}"
            )
        direct = 0
        for rec in rows(case / "m5out/committed.csv"):
            if (
                rec["kind"] == "borrower"
                and syms["markers"]["body"]
                <= int(rec["pc"], 0)
                < syms["body_end"]
            ):
                direct += 1
        out.append(
            dict(
                dataset=dataset,
                mode=mode,
                **{
                    k: other[k]
                    for k in (
                        "window_cycles",
                        "gate_to_exit_cycles",
                        "retired_save",
                        "retired_borrower",
                        "retired_load",
                        "unmatched_retired_save",
                    )
                },
                direct_owners=direct,
            )
        )
write_csv(HERE / "independent-check.csv", out)
print(
    "PASS mainSort full-resource configuration, budget accounting, and SAVE/LOAD checks."
)
