# SPDX-License-Identifier: BSD-3-Clause
"""Join retired H.264 gate calls to QEMU-checked outputs and Rename policy changes."""

import argparse
import configparser
import csv
import gzip
import json
import re
from collections import Counter
from pathlib import Path

from elftools.elf.elffile import ELFFile

BODIES = {"setup": "b_SetupFastFullPelSearch", "chroma": "b_chroma"}
POLICIES = {"setup": 0xF0, "chroma": 0xFF}
STEPS = (
    "regloan_cfg",
    "proreg_g",
    "proreg_f",
    "clr_g",
    "clr_f",
    "dasicscall",
    "body",
    "return_gate",
    "leave",
    "gate_ret",
)
WORDS = {
    "proreg_g": 0xFFF0300B,
    "proreg_f": 0xFFF0400B,
    "clr_g": 0x07F0200B,
    "clr_f": 0x07F0600B,
    "leave": 0x0000500B,
}
CHANGE = re.compile(
    r"\[tid:0\] \[sn:(\d+)\] regloan policy set old=(-?\d+) new=(-?\d+)"
)
ACCESS = re.compile(
    r"\[tid:0\] \[sn:(\d+)\] (regloan\.cfg|leave) rename access: (allowed|denied)"
)


def require(test, reason):
    if not test:
        raise ValueError(reason)


def csv_rows(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def verify_layout(elf_path, markers):
    named = {}
    bounds = {}
    with elf_path.open("rb") as stream:
        elf = ELFFile(stream)
        symbols = elf.get_section_by_name(".symtab")

        def addr(name):
            matches = {
                s["st_value"] for s in symbols.get_symbol_by_name(name) or []
            }
            require(
                len(matches) == 1, f"Ambiguous or missing ELF symbol {name}"
            )
            return matches.pop()

        def word(pc):
            (offset,) = elf.address_offsets(pc, 4)
            stream.seek(offset)
            return int.from_bytes(stream.read(4), "little")

        trusted = addr("__dasics_trusted_start"), addr("__dasics_trusted_end")
        untrusted = addr("__dasics_untrusted_start"), addr(
            "__dasics_untrusted_end"
        )
        for function, body in BODIES.items():
            lo, hi = addr(f"__{function}_text_lo"), addr(
                f"__{function}_text_hi"
            )
            require(
                untrusted[0] <= lo < hi <= untrusted[1],
                f"{function}: B code bounds",
            )
            bounds[function] = (lo, hi)
            for step in STEPS:
                symbol = body if step == "body" else f"{function}_{step}"
                pc = addr(symbol)
                require(
                    markers[symbol] == pc and pc not in named,
                    f"{symbol}: marker mismatch",
                )
                named[pc] = function, step
                lower, upper = (lo, hi) if step == "body" else trusted
                require(
                    lower <= pc < upper,
                    f"{symbol}: address outside its domain",
                )
                if step in WORDS:
                    require(
                        word(pc) == WORDS[step], f"{symbol}: wrong instruction"
                    )
                elif step == "regloan_cfg":
                    require(
                        word(pc) == (POLICIES[function] << 20 | 0x700B),
                        f"{symbol}: wrong policies",
                    )
                elif step == "dasicscall":
                    require(
                        word(pc) & 0x707F == 0x100B,
                        f"{symbol}: expected DASICSCALL.JR",
                    )
                    require(
                        pc + 4 == addr(f"{function}_return_gate"),
                        f"{symbol}: wrong return PC",
                    )
        a, b = sorted(bounds.values())
        require(a[1] <= b[0], "The two B code ranges overlap")
    return named, bounds


def verify_platform(batch, out):
    config = configparser.ConfigParser(interpolation=None)
    config.read(out / "config.ini")
    cpu = config["system.cpu"]
    for key, value in {
        "numThreads": 1,
        "numROBEntries": 96,
        "numPhysIntRegs": 128,
        "numPhysFloatRegs": 160,
        "dasicsNumBorrowCandidates": 31,
    }.items():
        require(cpu.getint(key) == value, f"Unexpected {key}")
    require(
        cpu["type"] == "BaseO3CPU" and cpu.getboolean("dasicsSaveProbe"),
        "O3 borrowing disabled",
    )
    require(
        config[cpu["clk_domain"]].getint("clock") == 500,
        "Unexpected CPU clock",
    )
    require(
        config["system.workload"].getboolean("dasics_init"),
        "DASICS process policy disabled",
    )
    require(
        Path(config["system.cpu.workload"]["executable"])
        == (batch / "guest/hw.elf"),
        "Wrong ELF",
    )
    log = (batch / "hardware/gem5.log").read_text()
    require(
        len(
            re.findall(
                r"^Exiting @ tick \d+ because exiting with last active thread context\. Guest exit code: 0$",
                log,
                re.M,
            )
        )
        == 1,
        "Guest did not exit normally",
    )


def policies(trace):
    changes, access = {}, {}
    with gzip.open(trace, "rt") as stream:
        for line in stream:
            if match := CHANGE.search(line):
                sn, old, new = map(int, match.groups())
                require(
                    sn not in changes, f"Duplicate policy change at SN {sn}"
                )
                changes[sn] = old, new
            elif match := ACCESS.search(line):
                sn, op, result = match.groups()
                require(int(sn) not in access, f"Duplicate verdict at SN {sn}")
                access[int(sn)] = op, result
    return changes, access


def validate(batch):
    out = batch / "hardware/m5out"
    verify_platform(batch, out)
    labels, ranges = verify_layout(
        batch / "guest/hw.elf",
        json.loads((batch / "markers.json").read_text()),
    )
    gold = csv_rows(batch / "joint-calls.csv")
    require(gold, "Empty QEMU comparison")
    changes, access = policies(out / "rename.log.gz")
    renamed, saved = {}, {}
    counts, by_bank = Counter(), Counter()
    gate = None
    step_index = order = 0
    last_tick = last_retired_sn = -1
    calls = []
    retirement_markers = 0
    issued_saves = issued_loads = retired_loads = 0
    for e in csv_rows(out / "gate-events.csv"):
        kind, stage, bank = e["kind"], e["stage"], e["bank"]
        tick, sn, pc = int(e["tick"]), int(e["sn"]), int(e["pc"], 0)
        require(
            tick >= last_tick and stage in ("rename", "retire"),
            f"Malformed event {e}",
        )
        last_tick = tick
        if stage == "rename":
            if kind in ("SAVE", "LOAD") or (
                kind == "marker" and labels[pc][1] in ("regloan_cfg", "leave")
            ):
                require(sn not in renamed, f"Duplicate Rename at SN {sn}")
                renamed[sn] = (kind, pc, e["owner"], bank, tick)
            issued_saves += kind == "SAVE"
            issued_loads += kind == "LOAD"
            continue
        require(sn >= last_retired_sn, f"Out-of-order retirement at SN {sn}")
        last_retired_sn = sn
        if kind in ("SAVE", "LOAD"):
            require(
                sn in renamed
                and renamed[sn][:4] == (kind, pc, e["owner"], bank),
                f"Unpaired prefix SN {sn}",
            )
            if kind == "LOAD":
                retired_loads += 1
                continue
            owner = int(e["owner"])
            require(
                owner > sn and owner not in saved,
                f"Duplicate SAVE for owner {owner}",
            )
            require(
                gate == "setup"
                and bank == "G"
                and ranges[gate][0] <= pc < ranges[gate][1],
                f"Unexpected retiring SAVE in {gate}: {e}",
            )
            saved[owner] = (pc, bank, order, tick)
            continue
        if kind == "borrower":
            require(
                sn in saved
                and saved[sn][:3] == (pc, bank, order)
                and gate == "setup",
                f"Borrower without a matching permitted SAVE: {e}",
            )
            calls[-1]["borrowers"] += 1
            by_bank[bank] += 1
            del saved[sn]
            continue
        require(
            kind == "marker" and pc in labels, f"Unknown retired marker: {e}"
        )
        function, step = labels[pc]
        if step == "regloan_cfg":
            require(
                gate is None and order < len(gold),
                f"Unexpected call entry at SN {sn}",
            )
            counts[function] += 1
            ref = gold[order]
            order += 1
            require(
                ref["function"] == function
                and int(ref["order"]) == order
                and int(ref["call"]) == counts[function],
                f"Call order differs at {order}",
            )
            gate = function
            calls.append(
                dict(
                    order=order,
                    function=gate,
                    call=counts[gate],
                    cfg_sn=sn,
                    cfg_tick=tick,
                    borrowers=0,
                )
            )
        require(
            gate == function and step == STEPS[step_index],
            f"Call {order}: expected {gate}/{STEPS[step_index]}, got {function}/{step} at SN {sn}",
        )
        if step in ("regloan_cfg", "leave"):
            op = "regloan.cfg" if step == "regloan_cfg" else "leave"
            transition = (
                (-1, POLICIES[gate])
                if step == "regloan_cfg"
                else (POLICIES[gate], -1)
            )
            require(
                sn in renamed and renamed[sn][:2] == ("marker", pc),
                f"Missing {op} Rename at SN {sn}",
            )
            require(
                changes.get(sn) == transition
                and access.get(sn) == (op, "allowed"),
                f"Incorrect authorization or policy at SN {sn}: {access.get(sn)} {changes.get(sn)}",
            )
            if step == "leave":
                calls[-1].update(leave_sn=sn, leave_tick=tick)
        step_index += 1
        retirement_markers += 1
        if step == "gate_ret":
            gate, step_index = None, 0
    require(
        gate is None
        and order == len(gold)
        and retirement_markers == len(STEPS) * order,
        "Incomplete gate trace",
    )
    require(
        counts["setup"] >= 4 and counts["chroma"] >= 256,
        f"Incomplete Foreman prefix: {counts}",
    )
    with (batch / "gate-calls.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=calls[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(calls)
    summary = dict(
        calls=dict(counts),
        retired_markers=retirement_markers,
        save_injected=issued_saves,
        save_retired=by_bank.total() + len(saved),
        retired_borrowers=dict(by_bank),
        saves_without_retired_owner=len(saved),
        load_injected=issued_loads,
        load_retired=retired_loads,
    )
    (batch / "gate-summary.json").write_text(
        json.dumps(summary, indent=2) + "\n"
    )
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    validate(parser.parse_args().batch.resolve())
