# SPDX-License-Identifier: BSD-3-Clause
"""Compare an identical cold call through A's first consumer of s0."""

import argparse
import configparser
import json
import struct
from collections import defaultdict
from pathlib import Path

from elftools.elf.elffile import ELFFile
from measure import (
    require,
    write_csv,
    write_json,
)
from prf_pressure_analyze import (
    decode_prf,
    lines,
)
from prf_pressure_pair_layout import (
    inspect_pair,
    saved_offset,
)
from run_prf_call_pair import model
from run_prf_pressure import cache_path

CASES = ("sw", "hw-off", "hw-on")


def first_read_pc(elf, resume):
    with elf.open("rb") as stream:
        text = ELFFile(stream).get_section_by_name(".text.trusted")
        words = struct.unpack_from(
            "<4I", text.data(), resume - text["sh_addr"]
        )
    require(
        words[0] == 0x36B00293
        and words[1] & 0x1FFF07F == 0x551063
        and words[2] == 0x40100293
        and words[3] & 0x1FFF07F == 0x541063,
        "Expected cold-result comparison followed by bne s0,t0 with t0=0x401",
    )
    return resume + 12


def trace_events(trace):
    events = defaultdict(list)
    kinds = {
        "retire",
        "send",
        "response",
        "save-inject",
        "save-sq",
        "save-retire",
        "borrow-release",
        "borrow-issue",
        "load-inject",
        "load-result",
        "load-retire",
        "load-consumer",
        "slot-commit",
        "save-resident",
        "rename",
    }
    with lines(trace) as stream:
        for line in stream:
            _, _, msg = line.partition(": PRF ")
            if msg.partition(" ")[0] not in kinds:
                continue
            tick, kind, fields = decode_prf(line)
            events[kind].append(dict(tick=tick, **fields))
    return events


def one(rows, **match):
    found = [r for r in rows if all(r[k] == v for k, v in match.items())]
    require(
        len(found) == 1, f"Expected one event for {match}, found {len(found)}"
    )
    return found[0]


def prefixes(events, name, start, end, slot, first_read):
    """Use dynamic owners to separate warm-ups, squashes and the cold call."""
    injected = events[f"{name}-inject"]
    committed = {r["sn"] for r in events[f"{name}-retire"]}
    injected_sns = {r["sn"] for r in injected}
    require(
        committed <= injected_sns and len(injected_sns) == len(injected),
        f"Missing or duplicate {name} injection",
    )
    rows = []
    for req in injected:
        sn, owner = req["sn"], req["owner"]
        if not start <= owner <= end:
            continue
        require(sn + 1 == owner, "Unexpected single-prefix/owner order")
        row = dict(request=req, committed=sn in committed)
        if sn in committed:
            row["retire"] = one(events[f"{name}-retire"], sn=sn, owner=owner)
            prefix = one(events["retire"], sn=sn, pc=req["pc"])
            guest = one(events["retire"], sn=owner, pc=req["pc"])
            row["owner_retire"] = guest
            require(
                prefix["tick"] <= guest["tick"], "Prefix retired after owner"
            )
            if name == "save":
                row["sq"] = one(events["save-sq"], sn=sn, va=slot, data=0x401)
                row["resident"] = one(
                    events["save-resident"], sn=sn, arch=8, addr=slot
                )
                row["release"] = one(
                    events["borrow-release"], save=sn, owner=owner
                )
                row["issue"] = one(
                    events["borrow-issue"], owner=owner, phys=req["phys"]
                )
                require(
                    row["sq"]["tick"]
                    <= prefix["tick"]
                    <= row["release"]["tick"]
                    <= row["issue"]["tick"]
                    <= guest["tick"],
                    "Invalid borrower release",
                )
            else:
                result = one(
                    events["load-result"], sn=sn, addr=slot, value=0x401
                )
                row["result"] = result
                row["consumer"] = one(
                    events["load-consumer"],
                    sn=owner,
                    src=0,
                    phys=result["phys"],
                )
                require(
                    req["pc"] == first_read
                    and result["tick"] <= prefix["tick"]
                    and result["phys"] == req["new"],
                    "Wrong s0 recovery",
                )
        rows.append(row)
    return rows


def measure_case(batch, tag, elf, symbols, int_regs=56):
    directory = batch / tag
    config = directory / "m5out/config.ini"
    period, settings = model(config, elf, 128, int_regs)
    require(
        settings.pop("system.cpu.dasicsSaveProbe").lower()
        == str(tag == "hw-on").lower(),
        f"{tag}: wrong borrowing configuration",
    )
    simulation = json.loads((directory / "simulation.json").read_text())
    require(
        simulation["process_exit_code"] == 0 and not simulation["timed_out"],
        f"{tag}: simulator did not exit successfully",
    )
    log = (directory / "run.log").read_text()
    require(
        "[OK] DASICS register protection: PRF pressure" in log.splitlines()
        and "because semi:ADP_Stopped_ApplicationExit." in log,
        f"{tag}: guest checks failed",
    )
    trace = config.with_name("debug.trace.gz")
    events = trace_events(trace)
    resume = symbols["prf_measure_return"]
    first_read = first_read_pc(elf, resume)
    # Prefixes share the guest PC. Their retirement records identify the
    # exact internal operations, including in older sequence-number layouts.
    internal = {
        r["sn"]
        for kind in ("save-retire", "load-retire")
        for r in events[kind]
    }
    guest = [r for r in events["retire"] if r["sn"] not in internal]
    start = one(guest, pc=symbols["caller_transfer"])
    end = one(guest, pc=first_read)
    window = [r for r in guest if start["sn"] <= r["sn"] <= end["sn"]]
    pcs = [r["pc"] for r in window]
    entry, last = symbols["callee_entry"], symbols["prf_writes_end"]
    slow = symbols["prf_slow_load"]
    require(
        sum(r["pc"] == slow and r["sn"] < start["sn"] for r in guest) == 4
        and sum(r["pc"] == slow for r in guest) == 5,
        "Expected four warm calls and one cold call",
    )
    require(
        len(set(pcs)) == len(pcs)
        and pcs[1] == symbols["protected_gate"]
        and pcs[
            pcs.index(symbols["gate_call"])
            + 1 : pcs.index(symbols["return_gate"])
        ]
        == list(range(entry, last + 4, 4))
        and pcs[-4:] == list(range(resume, first_read + 4, 4)),
        "Unexpected guest control flow in the cold window",
    )
    next_guest = next(r for r in guest if r["sn"] > end["sn"])
    require(
        next_guest["pc"] == first_read + 4,
        "A's s0 comparison did not fall through",
    )

    cold = one(window, pc=slow)
    packet = dict(
        sn=cold["sn"], addr=symbols["prf_cold_word"], pc=slow, size=8
    )
    send = one(events["send"], **packet)["tick"]
    response = one(events["response"], **packet)["tick"]
    cache = cache_path(trace, symbols, send, response)
    slot = symbols["context_frame"] + saved_offset(symbols, 8)
    saves, loads = (
        prefixes(events, name, start["sn"], end["sn"], slot, first_read)
        for name in ("save", "load")
    )
    saved = sum(r["committed"] for r in saves)
    loaded = sum(r["committed"] for r in loads)
    require(saved == loaded <= 1, "Expected one recovery per committed save")
    if tag != "hw-on":
        require(not saves and not loads, f"{tag}: unexpected prefix")
    if saved:
        leave = [
            r
            for r in events["slot-commit"]
            if start["sn"] < r["sn"] < end["sn"]
        ]
        one(leave, addr=slot, arch=8)
    resumed = one(window, pc=resume)
    last_write = one(window, pc=last - 4)
    last_rename = one(events["rename"], sn=last_write["sn"], pc=last - 4)
    b_ret = one(window, pc=last)
    require(
        last_rename["tick"] <= last_write["tick"] <= b_ret["tick"],
        "Final pressure write did not complete before B returned",
    )
    cycles = {}
    for metric, a, b in (
        ("return_cycles", start["tick"], resumed["tick"]),
        ("first_read_cycles", start["tick"], end["tick"]),
        ("cold_wait_cycles", send, response),
    ):
        require(b >= a and (b - a) % period == 0, f"Invalid interval {metric}")
        cycles[metric] = (b - a) // period
    summary = dict(**cycles, committed_saves=saved, committed_loads=loaded)
    detail = dict(
        **summary,
        elf=str(elf),
        ticks_per_cycle=period,
        call=start,
        resume=resumed,
        first_s0_read=end,
        next_pc=next_guest["pc"],
        cold_send=send,
        cold_response=response,
        last_pressure_write=last_write,
        last_pressure_rename=last_rename,
        b_ret=b_ret,
        warmup_committed_saves=sum(
            r["owner"] < start["sn"] for r in events["save-retire"]
        ),
        dram_commands=cache["dram_command_ticks"],
        saves=saves,
        loads=loads,
    )
    return summary, detail, pcs, settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument(
        "--int-regs",
        type=int,
        default=56,
        help="Expected integer physical registers in all three runs (default: 56)",
    )
    args = parser.parse_args()
    batch = args.batch.resolve()
    elfs = {}
    for tag in CASES:
        config = configparser.ConfigParser(interpolation=None)
        with (batch / tag / "m5out/config.ini").open() as stream:
            config.read_file(stream)
        elfs[tag] = Path(config["system.workload"]["bootloader"])
    require(
        elfs["hw-on"].samefile(elfs["hw-off"]),
        "Hardware runs used different ELFs",
    )
    symbols = inspect_pair({12: elfs["hw-off"]}, {12: elfs["sw"]})
    rows, details, sequences, configs = [], {}, {}, {}
    for tag in CASES:
        mode = "sw" if tag == "sw" else "hw"
        summary, details[tag], sequences[tag], configs[tag] = measure_case(
            batch, tag, elfs[tag], symbols[mode][12], args.int_regs
        )
        rows.append(dict(gate=tag, **summary))
    require(
        configs["sw"] == configs["hw-off"] == configs["hw-on"],
        "Unexpected platform differences",
    )
    require(
        sequences["hw-off"] == sequences["hw-on"],
        "Hardware guest paths differ",
    )
    write_csv(batch / "summary.csv", rows, rows[0].keys())
    write_json(batch / "summary.json", details)
    for row in rows:
        print(row)


if __name__ == "__main__":
    main()
