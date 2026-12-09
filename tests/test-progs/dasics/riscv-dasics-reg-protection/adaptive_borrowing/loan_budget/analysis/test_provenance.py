"""Offline checks for delayed restoration, overwrite, and architectural slot reuse."""

import csv
import json
import os
import tempfile
from pathlib import Path

from elftools.elf.elffile import ELFFile
from verify import (
    Timing,
    provenance,
)


def check_synthetic():
    elf = Path(os.environ["DASICS_HELDOUT_BATCH"]) / "guest/immediate.elf"
    with elf.open("rb") as src:
        ctx = (
            ELFFile(src)
            .get_section_by_name(".symtab")
            .get_symbol_by_name("__dasics_context_base")[0]["st_value"]
        )
    fields = "tick sn pc event tid phase function call generation bank arch slot origin_sn origin_phase owner phys".split()
    data = []

    def row(
        t,
        s,
        pc,
        k,
        p="warmup",
        f="",
        call=0,
        g=0,
        arch=-1,
        birth=0,
        which="",
        owner=0,
    ):
        data.append(
            dict(
                zip(
                    fields,
                    [
                        t,
                        s,
                        hex(pc),
                        k,
                        0,
                        p,
                        f,
                        call,
                        g,
                        "G" if birth else "",
                        arch,
                        hex(ctx + 8 * (arch - 1)) if birth else "0",
                        birth,
                        which,
                        owner,
                        -1,
                    ],
                    strict=True,
                )
            )
        )

    row(10, 4, 100, "protect", f="setup", call=1, g=4)
    row(
        20,
        7,
        140,
        "save",
        f="setup",
        call=1,
        g=4,
        arch=8,
        birth=7,
        which="warmup",
        owner=8,
    )
    row(30, 12, 60, "begin", "roi")
    row(30, 12, 60, "live_begin", "roi", "setup", 1, 4, 8, 7, "warmup")
    row(40, 19, 160, "load", "roi", "setup", 1, 4, 8, 7, "warmup", 20)
    row(50, 24, 104, "protect", "roi", "chroma", 5, 24)
    row(60, 27, 180, "save", "roi", "chroma", 5, 24, 8, 27, "roi", 28)
    row(70, 31, 184, "save", "roi", "chroma", 5, 24, 9, 31, "roi", 32)
    row(80, 36, 188, "overwrite", "roi", "chroma", 5, 24, 8, 27, "roi")
    row(90, 40, 60, "live_end", "roi", "chroma", 5, 24, 9, 31, "roi")
    row(90, 40, 60, "end", "roi")

    def write(case, seq):
        with (case / "m5out/provenance.csv").open("w", newline="") as out:
            w = csv.DictWriter(out, fieldnames=fields)
            w.writeheader()
            w.writerows(seq)

    with tempfile.TemporaryDirectory(prefix="check-loan-origins-") as tmp:
        batch = Path(tmp)
        case = batch / "k2"
        (case / "m5out").mkdir(parents=True)
        (case / "markers.json").write_text(
            json.dumps({"setup_proreg_g": 100, "chroma_proreg_g": 104})
        )
        (case / "command.json").write_text(
            json.dumps(["sim", str(elf), "--", "guest"])
        )
        t = Timing(
            [dict(function="chroma", gen=24, save=2)],
            [],
            [],
            {
                27: (60, 28, 180, 24, "chroma", 1),
                31: (70, 32, 184, 24, "chroma", 1),
            },
            {19: (40, 20, 160)},
            0,
            (30, 12),
            (90, 40),
        )
        write(case, data)
        counts, boundaries, versions = provenance(batch, "k2", t)
        assert (
            counts["setup", "load"] == 1
            and counts["setup", "save"] == 0
            and counts["chroma", "save"] == 2
        )
        assert len(versions) == 3
        relevant = next(
            r
            for r in boundaries
            if r["function"] == "chroma" and r["cohort"] == "saved_in_roi"
        )
        assert (
            relevant["overwritten_in_roi"]
            == relevant["still_live_at_end"]
            == 1
        )
        for bad in (
            data[:3] + data[4:],
            data[:4] + [dict(data[4], origin_sn=27)] + data[5:],
            data[:8] + [dict(data[8], slot=hex(ctx + 88))] + data[9:],
            data[:9] + data[10:],
        ):
            write(case, bad)
            try:
                provenance(batch, "k2", t)
            except ValueError:
                continue
            raise AssertionError("Illegal source attribution passed")


if __name__ == "__main__":
    check_synthetic()
    print(
        "PASS carry-in, slot reuse, cold overwrite, end-live and corrupt attribution cases"
    )
