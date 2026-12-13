# SPDX-License-Identifier: BSD-3-Clause
"""Check the archived task outcomes and single-register timelines."""

import csv
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read(name, delimiter=","):
    with (HERE / name).open(newline="") as stream:
        return list(csv.DictReader(stream, delimiter=delimiter))


def main():
    if not __debug__:
        raise RuntimeError("Run without -O to enable assertions.")
    baseline = read("s0-summary.tsv", "\t")
    assert len(baseline) == 14 and all(r["exit_code"] == "0" for r in baseline)
    early, middle, late = read("s0-timing.csv")
    assert all(r["result"] == "0x401" for r in (early, middle, late))
    assert early["restore"] == "P47" and not early["capture"]
    for r in (middle, late):
        assert r["restore"] == "SQ -> P35" and r["capture"] == r["permit"]
        assert int(r["sq_forward"]) < int(r["store_ack"])
    assert int(middle["sq_forward"]) < int(middle["store_send"])
    assert int(late["store_send"]) < int(late["sq_forward"])
    assert late["owner_written"] == "0x315"
    print("PASS s0: 14 prior runs and three redirect timings.")

    jobs = read("status.tsv", "\t")
    names = {row["case"] for row in jobs}
    assert len(names) == len(jobs) == 97
    assert {"limits", "protection", "edges", "nonbranch", "regloan"} <= names
    assert all(row["exit_code"] == "0" for row in jobs)
    groups = read("groups.csv")
    assert len({(r["group"], r["case"]) for r in groups}) == len(groups)
    counts = Counter(r["group"] for r in groups)
    assert counts == {"limits": 20, "protection": 15}
    assert all(row["result"] == "PASS" for row in groups)
    assert (HERE / "verification.txt").read_text().endswith(" rc=0\n")

    rows = read("registers.csv")
    registers = {f"x{i}" for i in range(1, 32)} | {f"f{i}" for i in range(32)}
    assert len(rows) == len(registers)
    assert {r["reg"] for r in rows} == registers
    for row in rows:
        reg = row["reg"]
        index = int(reg[1:])
        if reg.startswith("x"):
            assert f"gpr-{index}" in names
            slot = index - 1
            # The stack pointer holds its guest address.
            value = 0x8000D000 if index == 2 else 0x400 + index
        else:
            assert f"fpr-{index}" in names
            slot = 32 + index
            # Check NaN payloads and negative zero as raw bits.
            value = 0x7FF8000000000100 + index if index % 2 else 1 << 63
        assert int(row["slot"], 0) == 0x8000A000 + slot * 8, reg
        assert int(row["value"], 0) == value, reg
        assert int(row["save"]) + 1 == int(row["owner"]), reg
        assert row["capture"] == row["permit"], reg
        assert int(row["permit"]) <= int(row["issue"]), reg
        order = ("issue", "wb", "retire", "send", "ack", "restored")
        times = [int(row[field]) for field in order]
        assert all(a < b for a, b in zip(times, times[1:])), reg
    print("PASS functional: 97 jobs, 20 limit and 15 protection subcases.")
    print("PASS scalar: 63 matching slots, values and capture timelines.")


if __name__ == "__main__":
    main()
