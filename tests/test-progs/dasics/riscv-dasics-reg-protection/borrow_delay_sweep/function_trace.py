# SPDX-License-Identifier: BSD-3-Clause
"""Validate the CPU configuration and the lifetime of observed loan prefixes."""

import configparser
import csv
import json
import re
from collections import Counter
from pathlib import Path

from elftools.elf.elffile import ELFFile

POLICIES = ("sw", "off", *map(str, range(9)))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text())


def read_rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def exit_tick(log):
    ticks = re.findall(
        r"^Exiting @ tick (\d+) because exiting with last active thread context\. Guest exit code: 0$",
        log.read_text(),
        re.M,
    )
    require(len(ticks) == 1, f"Missing successful guest exit: {log}")
    return int(ticks[0])


def verify_core(out, elf, policy):
    cfg = configparser.ConfigParser(interpolation=None)
    with (out / "config.ini").open() as f:
        cfg.read_file(f)
    cpu = cfg["system.cpu"]
    enabled = policy not in ("sw", "off")
    fields = (
        "numThreads",
        "numROBEntries",
        "numPhysIntRegs",
        "numPhysFloatRegs",
        "dasicsNumBorrowCandidates",
        "dasicsBorrowWaitCycles",
    )
    require(
        [cpu.getint(k) for k in fields]
        == [1, 96, 128, 160, 31, int(policy) if enabled else 0]
        and cpu.getboolean("dasicsSaveProbe") == enabled
        and cfg[cpu["clk_domain"]].getint("clock") == 500
        and Path(cfg["system.cpu.workload"]["executable"]).samefile(elf),
        f"Unexpected simulator configuration: {out}",
    )
    with elf.open("rb") as f:
        symbols = ELFFile(f).get_section_by_name(".symtab")

        def symbol(name):
            return symbols.get_symbol_by_name(name)[0]["st_value"]

        require(symbol("__dasics_context_size") == 512, "Unexpected frame ABI")
        return symbol("__dasics_untrusted_start"), symbol(
            "__dasics_untrusted_end"
        )


def loan_events(out, policy, end):
    events = read_rows(out / "prefix-events.csv")
    borrowers = read_rows(out / "borrower-retire.csv")
    marks = read_json(out / "prefix-checkpoints.json")
    require(
        read_json(out / "prefix-armed.json")["start_tick"] == 0
        and marks
        and marks[-1]["tick"] == end
        and marks[-1]["events"] == len(events),
        "Incomplete prefix trace",
    )
    injections = {}
    retired = set()
    saved = {}
    counts = Counter()
    for e in events:
        sn, owner, tick = int(e["sn"]), int(e["owner"]), int(e["tick"])
        identity = (owner, e["pc"], e["bank"], e["arch"], e["kind"])
        if e["stage"] == "inject":
            require(
                sn not in injections and sn < owner, "Invalid prefix injection"
            )
            injections[sn] = (identity, tick)
        else:
            require(
                e["stage"] == "retire"
                and sn not in retired
                and sn in injections
                and injections[sn][0] == identity
                and injections[sn][1] <= tick,
                "Invalid prefix retirement",
            )
            retired.add(sn)
            if e["kind"] == "SAVE":
                require(owner not in saved, "Repeated SAVE for a borrower")
                saved[owner] = (e["pc"], e["bank"], tick)
        counts[e["kind"], e["stage"]] += 1
    owners = set()
    for row in borrowers:
        sn = int(row["sn"])
        require(
            sn not in owners
            and sn in saved
            and saved[sn][:2] == (row["pc"], row["bank"])
            and saved[sn][2] <= int(row["tick"]),
            "Retired borrower and SAVE disagree",
        )
        owners.add(sn)
    if policy in ("sw", "off"):
        require(
            not events and not borrowers, "Borrowing active in disabled run"
        )
    return (
        dict(
            save_injected=counts["SAVE", "inject"],
            save_retired=counts["SAVE", "retire"],
            load_injected=counts["LOAD", "inject"],
            load_retired=counts["LOAD", "retire"],
            all_retired_borrowers=len(borrowers),
        ),
        borrowers,
    )
