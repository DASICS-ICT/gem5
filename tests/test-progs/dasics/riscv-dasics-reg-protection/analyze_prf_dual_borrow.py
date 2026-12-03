# SPDX-License-Identifier: BSD-3-Clause
"""Compare the marginal cost of lending s0 and s1 during one measured call."""

import argparse
import configparser
import json
import re
import struct
from pathlib import Path

from analyze_prf_s0_borrow import (
    one,
    trace_events,
)
from elftools.elf.elffile import ELFFile
from measure import (
    require,
    write_csv,
    write_json,
)
from prf_pressure_analyze import lines
from prf_pressure_pair_layout import (
    saved_offset,
    stack_transfer,
)
from run_prf_call_pair import model
from run_prf_pressure import cache_path

POLICIES = {"sw": 0, "off": 0, "s0": 1, "s01": 2}
LABELS = (
    "marginal_call",
    "marginal_warm_call",
    "protected_gate",
    "gate_call",
    "return_gate",
    "callee_entry",
    "marginal_b_ret",
    "marginal_add",
    "marginal_check",
    "marginal_cold_load",
    "marginal_cold_word",
    "marginal_hot_word",
    "context_frame",
    "context_frame_end",
    "prefix_s0_slot",
    "prefix_s1_slot",
    "prefix_pressure_begin",
    "prefix_pressure_end",
)


def image(path, software):
    with path.open("rb") as stream:
        elf = ELFFile(stream)
        symtab = elf.get_section_by_name(".symtab")
        labels = {
            k: symtab.get_symbol_by_name(k)[0]["st_value"] for k in LABELS
        }
        trusted = elf.get_section_by_name(".text.trusted")
        text = trusted.data()
        gate = labels["protected_gate"] - trusted["sh_addr"]
        restore = labels["marginal_cold_load"] + 4 - trusted["sh_addr"]
        slots = [saved_offset(labels, reg) for reg in (8, 9)]
        for i, offset in enumerate(slots):
            require(
                labels[f"prefix_s{i}_slot"]
                == labels["context_frame"] + offset,
                f"Wrong s{i} slot in {path}",
            )
        if software:
            # sd s0/s1 and clear them before entry; ld s0/s1 on return.
            enter_words = (
                stack_transfer(8, slots[0], True),
                stack_transfer(9, slots[1], True),
                0x413,
                0x493,
            )
            exit_words = tuple(
                stack_transfer(reg, offset, False)
                for reg, offset in zip((8, 9), slots)
            )
        else:
            enter_words, exit_words = (0x0030300B,), (0x0000500B,)
        for offset, words in ((gate + 8, enter_words), (restore, exit_words)):
            require(
                struct.unpack_from(f"<{len(words)}I", text, offset) == words,
                "Unexpected s0/s1 gate instructions",
            )
        pos = labels["marginal_add"] - trusted["sh_addr"]
        require(
            text[pos : pos + 4] == bytes.fromhex("b3029400"),
            "The timed consumer must be add t0,s0,s1",
        )
        b = elf.get_section_by_name(".text.untrusted")
        start = labels["callee_entry"] - b["sh_addr"]
        end = labels["marginal_b_ret"] - b["sh_addr"] + 4
        body = b.data()[start:end]
        require(
            body[:4] == bytes.fromhex("b36f9400"),
            "Expected B to measure s0 | s1 in t6",
        )
        require(body[-4:] == bytes.fromhex("67800000"), "Expected B's ret")
    return labels, body


def check_operands(trace, operations):
    """Check the exact surviving dynamic instructions, including register values."""
    pcs = {ev["sn"]: (ev["pc"], values) for ev, values in operations}
    seen = set()
    with lines(trace) as source:
        for line in source:
            if "Execute: Processing PC" not in line:
                continue
            sn = int(line.rsplit("[sn:", 1)[-1].split("]", 1)[0])
            if sn not in pcs:
                continue
            pc, values = pcs[sn]
            require(f"PC ({pc:#x}=>" in line, "Execute/retire PC mismatch")
            for index, value in enumerate(values):
                op = (
                    r"Access to int register \d+, has data"
                    if index < len(values) - 1
                    else r"Setting int register \d+ to"
                )
                printed = hex(value) if value else "0"
                require(
                    re.search(rf"RegFile: {op} {printed}\b", next(source)),
                    f"Unexpected operand {index} of {pc:#x} SN {sn}",
                )
            seen.add(sn)
    require(seen == pcs.keys(), "Missing measured operation at Execute")


def software_transfers(trace, events, window, labels):
    """Follow the measured sd source into the SQ and each ld to writeback."""
    frame = labels["context_frame"]
    stores, loads = {}, {}
    for i in range(2):
        slot = labels[f"prefix_s{i}_slot"]
        store = one(window, pc=labels["protected_gate"] + 8 + 4 * i)
        load = one(window, pc=labels["marginal_cold_load"] + 4 + 4 * i)
        mem = dict(sn=load["sn"], pc=load["pc"], addr=slot, size=8)
        one(events["send"], **mem)
        response = one(events["response"], **mem)
        stores[store["sn"]] = (slot, 0x401 + i)
        loads[load["sn"]] = (slot, 0x401 + i, response["tick"])

    evidence = {}
    with lines(trace) as source:
        for line in source:
            if "Executing store PC" in line:
                sn = int(line.rsplit("[sn:", 1)[1].split("]", 1)[0])
                if sn in stores:
                    slot, value = stores[sn]
                    require(
                        next(source).rstrip().endswith(f"has data {frame:#x}")
                        and next(source)
                        .rstrip()
                        .endswith(f"has data {value:#x}")
                        and re.search(
                            rf"Doing write to store idx \d+, addr {slot:#x} "
                            rf"\| storeHead:\d+ \[sn:{sn}\]",
                            next(source),
                        ),
                        f"Software sd {sn} did not write {value:#x} to {slot:#x}",
                    )
                    evidence[sn] = dict(op="sd", addr=slot, value=value)
            elif "PRF response tid=0 sn=" in line:
                sn = int(line.split(" sn=", 1)[1].split()[0])
                if sn in loads:
                    slot, value, tick = loads[sn]
                    require(
                        re.search(
                            rf"RegFile: Setting int register \d+ to {value:#x}\b",
                            next(source),
                        ),
                        f"Software ld {sn} did not write back {value:#x}",
                    )
                    evidence[sn] = dict(
                        op="ld", addr=slot, value=value, tick=tick
                    )
    require(
        evidence.keys() == stores.keys() | loads.keys(),
        "Missing software gate memory operation",
    )
    return [dict(sn=sn, **evidence[sn]) for sn in sorted(evidence)]


def prefix_evidence(events, start, end, labels, allowed):
    guest_retire = events["retire"]
    details = {}
    for kind in ("save", "load"):
        transfers = []
        injections = [
            r
            for r in events[f"{kind}-inject"]
            if start["sn"] < r["owner"] <= end["sn"]
        ]
        require(
            allowed or not injections, "Disabled borrowing injected a prefix"
        )
        for retire in events[f"{kind}-retire"]:
            sn, owner = retire["sn"], retire["owner"]
            if not start["sn"] < owner <= end["sn"]:
                continue
            req = one(injections, sn=sn, owner=owner)
            op = one(guest_retire, sn=sn, pc=req["pc"])
            consumer = one(guest_retire, sn=owner, pc=req["pc"])
            require(
                op["tick"] <= consumer["tick"] and sn < owner,
                "Prefix retired after owner",
            )
            transfer = dict(request=req, retired=retire)
            if kind == "save":
                resident = one(
                    events["save-resident"], sn=sn, phys=req["phys"]
                )
                arch = resident["arch"]
                slot = labels[f"prefix_s{arch - 8}_slot"]
                require(
                    resident["addr"] == slot
                    and req["free"] == 0
                    and labels["prefix_pressure_begin"]
                    <= req["pc"]
                    < labels["prefix_pressure_end"],
                    "Unexpected SAVE slot, allocation state or borrower",
                )
                sq = one(
                    events["save-sq"], sn=sn, va=slot, data=0x401 + arch - 8
                )
                permit = one(events["borrow-release"], save=sn, owner=owner)
                issue = one(
                    events["borrow-issue"], owner=owner, phys=req["phys"]
                )
                require(
                    sq["tick"]
                    <= retire["tick"]
                    <= permit["tick"]
                    <= issue["tick"]
                    <= consumer["tick"],
                    "Invalid SAVE ordering",
                )
                transfer.update(sq=sq, permit=permit, issue=issue)
            else:
                arch = req["arch"]
                slot = labels[f"prefix_s{arch - 8}_slot"]
                result = one(
                    events["load-result"],
                    sn=sn,
                    addr=slot,
                    phys=req["new"],
                    value=0x401 + arch - 8,
                )
                require(
                    owner == end["sn"]
                    and req["addr"] == slot
                    and retire["arch"] == arch
                    and result["tick"] <= retire["tick"],
                    "Unexpected restored value or owner",
                )
                transfer["result"] = result
            require(arch in allowed, f"Policy cannot borrow x{arch}")
            transfers.append(dict(arch=arch, slot=slot, **transfer))
        details[kind] = transfers
        details[f"{kind}_injected"] = len(injections)
    saved = sorted(t["arch"] for t in details["save"])
    loaded = sorted(t["arch"] for t in details["load"])
    require(
        saved == loaded and len(set(saved)) == len(saved),
        "Committed spills and restorations differ",
    )
    return details


def read_case(directory, mode, capacity):
    config_path = directory / "m5out/config.ini"
    config = configparser.ConfigParser(interpolation=None)
    with config_path.open() as stream:
        config.read_file(stream)
    elf = Path(config["system.workload"]["bootloader"])
    labels, body = image(elf, software=mode == "sw")
    period, settings = model(config_path, elf, 128, capacity)
    require(
        settings.pop("system.cpu.dasicsSaveProbe").lower() == "true"
        and int(settings.pop("system.cpu.dasicsNumBorrowCandidates"))
        == POLICIES[mode],
        "Unexpected borrowing policy",
    )
    require(
        int(settings.pop("system.cpu.numPhysIntRegs")) == capacity,
        "Unexpected integer physical register capacity",
    )
    simulation = json.loads((directory / "simulation.json").read_text())
    log = (directory / "run.log").read_text()
    require(
        simulation["process_exit_code"] == 0
        and not simulation["timed_out"]
        and "[OK] DASICS register protection: PRF pressure" in log.splitlines()
        and "because semi:ADP_Stopped_ApplicationExit." in log,
        "Guest failed",
    )

    trace = config_path.with_name("debug.trace.gz")
    events = trace_events(trace)
    # Internal operations share guest PCs. Retiring a prefix cannot end the ROI.
    internal = {
        r["sn"] for k in ("save-retire", "load-retire") for r in events[k]
    }
    guest = [r for r in events["retire"] if r["sn"] not in internal]
    start = one(guest, pc=labels["marginal_call"])
    add = one(guest, pc=labels["marginal_add"])
    window = [r for r in guest if start["sn"] <= r["sn"] <= add["sn"]]
    before = [r for r in guest if r["sn"] < start["sn"]]
    require(
        sum(r["pc"] == labels["marginal_warm_call"] for r in before) == 4
        and sum(r["pc"] == labels["marginal_b_ret"] for r in before) == 4
        and sum(r["pc"] == labels["marginal_b_ret"] for r in guest) == 5,
        "Expected four warm calls and one formal call",
    )
    entry = one(window, pc=labels["callee_entry"])
    ret = one(window, pc=labels["marginal_b_ret"])
    b_path = [r["pc"] for r in window if entry["sn"] <= r["sn"] <= ret["sn"]]
    require(
        b_path == list(range(entry["pc"], ret["pc"] + 4, 4)),
        "Unexpected guest path in B",
    )
    # Hardware uses implicit zero sources, so only its OR result writes the PRF.
    # For software, the two actual cleared registers are read from the PRF.
    entry_values = (0, 0, 0) if mode == "sw" else (0,)
    check_operands(
        trace, [(entry, entry_values), (add, (0x401, 0x402, 0x803))]
    )
    check = one(guest, pc=labels["marginal_check"])
    next_pc = next(r["pc"] for r in guest if r["sn"] > check["sn"])
    require(
        add["sn"] < check["sn"] and next_pc == check["pc"] + 4,
        "A did not take the successful result path",
    )
    cold = one(window, pc=labels["marginal_cold_load"])
    packet = dict(sn=cold["sn"], addr=labels["marginal_cold_word"], size=8)
    send, response = (
        one(events[k], **packet)["tick"] for k in ("send", "response")
    )
    cache = cache_path(
        trace,
        {"prf_cold_word": packet["addr"], "prf_slow_load": cold["pc"]},
        send,
        response,
    )
    transfers = prefix_evidence(
        events, start, add, labels, range(8, 8 + POLICIES[mode])
    )

    def cycles(begin, end):
        n, remainder = divmod(end - begin, period)
        require(n >= 0 and remainder == 0, "Invalid retirement interval")
        return n

    row = dict(
        int_regs=capacity,
        policy=mode,
        call_to_b_ret=cycles(start["tick"], ret["tick"]),
        b_ret_to_add=cycles(ret["tick"], add["tick"]),
        call_to_add=cycles(start["tick"], add["tick"]),
        cold_wait=cycles(send, response),
        saves=len(transfers["save"]),
        loads=len(transfers["load"]),
    )
    detail = dict(
        **row,
        elf=str(elf),
        ticks_per_cycle=period,
        call=start,
        entry=entry,
        b_ret=ret,
        add=add,
        cold_send=send,
        cold_response=response,
        dram_commands=cache["dram_command_ticks"],
        prefixes=transfers,
    )
    if (
        mode == "sw"
        and labels["context_frame_end"] - labels["context_frame"] == 512
    ):
        detail["software_transfers"] = software_transfers(
            trace, events, window, labels
        )
    return row, detail, (labels, body), settings, [r["pc"] for r in window]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("--int-regs", type=int, nargs="+", default=[56, 57])
    args = parser.parse_args()
    rows, deltas, details = [], [], {}
    reference_layout = reference_config = hardware_elf = hardware_path = None
    for capacity in args.int_regs:
        group = {}
        for mode in POLICIES:
            case = f"int{capacity}/{mode}"
            row, detail, layout, config, path = read_case(
                args.batch / case, mode, capacity
            )
            if reference_config is None:
                reference_config, reference_layout = config, layout
            require(
                config == reference_config,
                f"{case}: unpaired platform parameters",
            )
            require(
                layout == reference_layout,
                f"{case}: unpaired workload layout or B text",
            )
            if mode != "sw":
                elf = Path(detail["elf"])
                if hardware_elf is None:
                    hardware_elf, hardware_path = elf, path
                require(
                    elf.samefile(hardware_elf) and path == hardware_path,
                    f"{case}: hardware ELF or guest path differs",
                )
            group[mode] = row
            details[case] = detail
            rows.append(row)
        for before, after in (("off", "s0"), ("s0", "s01"), ("sw", "s01")):
            delta = {
                k: group[before][k] - group[after][k]
                for k in ("call_to_b_ret", "b_ret_to_add", "call_to_add")
            }
            deltas.append(
                dict(
                    int_regs=capacity,
                    baseline=before,
                    compared=after,
                    **delta,
                    saved_percent=100
                    * delta["call_to_add"]
                    / group[before]["call_to_add"],
                )
            )
    for filename, records in (("summary.csv", rows), ("marginal.csv", deltas)):
        write_csv(args.batch / filename, records, records[0].keys())
    write_json(args.batch / "summary.json", details)
    for row in deltas:
        print(row)


if __name__ == "__main__":
    main()
