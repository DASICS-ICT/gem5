# SPDX-License-Identifier: BSD-3-Clause
"""Rank observed ordinary Rename pressure by bank and containing ELF symbol."""

import csv
import json
import sys
from bisect import bisect_right
from collections import (
    Counter,
    defaultdict,
)
from pathlib import Path

from elftools.elf.elffile import ELFFile

batch = Path(__file__).resolve().parent


def functions(binary):
    with binary.open("rb") as stream:
        symbols = ELFFile(stream).get_section_by_name(".symtab")
        bypc = {}
        for s in symbols.iter_symbols():
            if s["st_info"]["type"] == "STT_FUNC" and s["st_size"] > 0:
                pc = s["st_value"]
                if pc not in bypc or (
                    s["st_size"],
                    s.name.startswith("__"),
                ) > (bypc[pc][0], bypc[pc][1].startswith("__")):
                    bypc[pc] = (s["st_size"], s.name)
    pcs = sorted(bypc)

    def resolve(addr):
        i = bisect_right(pcs, addr) - 1
        if i < 0:
            return "unknown"
        start = pcs[i]
        size, name = bypc[start]
        return name if addr < start + size else "unknown"

    return resolve


def profile(case_dir):
    meta = json.loads((case_dir / "command.json").read_text())
    resolve = functions(Path(meta["elf"]))
    counts = Counter()
    rejects = defaultdict(set)
    best = {}
    rows = []
    with (case_dir / "pressure.csv").open() as f:
        for r in csv.DictReader(f):
            if not all(r.values()):
                continue
            pc = int(r["pc"], 16)
            key = (r["bank"], resolve(pc), r["pc"], r["op"], r["opcode"])
            counts[key, r["event"]] += 1
            if r["event"] == "reject":
                rejects[key].add(r["sn"])
            if r["event"] == "retired_near":
                best[key] = min(best.get(key, float("inf")), int(r["free"]))
    for k in {key for key, ev in counts}:
        rows.append(
            dict(
                bank=k[0],
                symbol=k[1],
                pc=k[2],
                op=k[3],
                mnemonic=k[4],
                rejects=counts[k, "reject"],
                distinct_rejected=len(rejects[k]),
                retired_rejected=counts[k, "retired_reject"],
                min_free_after=best.get(k, ""),
            )
        )
    rows.sort(
        key=lambda e: (
            -e["retired_rejected"],
            -e["rejects"],
            999 if e["min_free_after"] == "" else e["min_free_after"],
            e["pc"],
        )
    )
    dest = case_dir / "pressure-pcs.csv"
    with dest.open("w", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=(
                "bank",
                "symbol",
                "pc",
                "op",
                "mnemonic",
                "rejects",
                "distinct_rejected",
                "retired_rejected",
                "min_free_after",
            ),
        )
        writer.writeheader()
        writer.writerows(rows)
    print(case_dir.name, rows[:8])


if __name__ == "__main__":
    for name in sys.argv[1:] or ["h264ref-01", "bzip2-01", "bzip2-02"]:
        profile(batch / "native" / name)
