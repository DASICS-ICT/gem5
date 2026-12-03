# SPDX-License-Identifier: BSD-3-Clause
"""Compare floating-register borrowing through B's return and A's first FMA."""

import argparse
import configparser
import json
import re
from collections import defaultdict
from pathlib import Path

from analyze_prf_s0_borrow import one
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
from run_prf_pressure import cache_path

VALUES = {8: 0x3FF8000000000000, 9: 0x4000000000000000, 18: 0x3FE0000000000000}
RESULT = 0x400C000000000000
MARKERS = (
    "roi_start",
    "roi_protect",
    "b_ret",
    "cold_load",
    "leave",
    "consumer",
)
EXEC = re.compile(r"Execute: Processing PC \((0x[0-9a-f]+)=>.*?\[sn:(\d+)\]")
READ = re.compile(r"Access to (float|int) register (\d+),? has data (\w+)")
WRITE = re.compile(r"Setting (float|int) register (\d+) to (\w+)")


def settings(case, elf, capacity, enabled):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.optionxform = str
    with (case / "m5out/config.ini").open() as stream:
        cfg.read_file(stream)
    cpu = cfg["system.cpu"]
    require(
        cpu["type"] == "BaseO3CPU"
        and cpu.getint("numROBEntries") == 128
        and cpu.getint("numPhysIntRegs") == 56
        and cpu.getint("numPhysFloatRegs") == capacity
        and cpu.getboolean("dasicsSaveProbe") == enabled
        and cpu.getint("numThreads") == 1,
        f"{case}: unexpected O3 settings",
    )
    for section, key in (
        ("system.workload", "bootloader"),
        ("system.workload.semihosting", "cmd_line"),
    ):
        require(Path(cfg[section][key]).samefile(elf), f"{case}: ELF differs")
    period = cfg[cpu["clk_domain"]].getint("clock")
    require(period == 500, f"{case}: unexpected clock")
    del cpu["dasicsSaveProbe"], cpu["numPhysFloatRegs"]
    return period, {s: dict(cfg[s]) for s in cfg.sections()}


def parse_trace(path, observe_pcs, consumer_pc):
    events = defaultdict(list)
    executions = {}
    current = None
    issue = re.compile(
        rf"Issuing instruction PC \({consumer_pc:#x}=>.*?\[sn:(\d+)\]"
    )
    with lines(path) as stream:
        for line in stream:
            if current is not None and ": RegFile: " in line:
                for pattern, key in ((READ, "reads"), (WRITE, "writes")):
                    access = pattern.search(line)
                    if access:
                        bank, phys, value = access.groups()
                        current[key].append(
                            dict(bank=bank, phys=int(phys), bits=int(value, 0))
                        )
                continue
            current = None
            if "Execute: Processing PC " in line:
                insn = EXEC.search(line)
                if insn and int(insn[1], 16) in observe_pcs:
                    sn = int(insn[2])
                    current = dict(
                        sn=sn,
                        pc=int(insn[1], 16),
                        tick=int(line.split(":", 1)[0]),
                        reads=[],
                        writes=[],
                    )
                    executions[sn] = current
            elif "Issuing instruction PC " in line:
                entry = issue.search(line)
                if entry:
                    events["consumer-issue"].append(
                        dict(sn=int(entry[1]), tick=int(line.split(":", 1)[0]))
                    )
            elif ": PRF " in line or ": FPR " in line:
                msg = line.split(": ", 2)[2]
                bank, kind = msg.split(None, 2)[:2]
                if (
                    kind == "rename"
                    and bank == "FPR"
                    and f"pc={consumer_pc:#x} " in msg
                ):
                    tick, _, fields = decode_prf(line)
                    events["consumer-rename"].append(dict(tick=tick, **fields))
                elif kind in (
                    "protect",
                    "retire",
                    "send",
                    "response",
                    "slot-commit",
                    "save-inject",
                    "save-retire",
                    "save-sq",
                    "save-resident",
                    "borrow-release",
                    "borrow-issue",
                    "load-inject",
                    "load-retire",
                    "load-result",
                    "load-wait",
                    "load-consumer",
                ):
                    tick, _, fields = decode_prf(line)
                    events[kind].append(dict(bank=bank, tick=tick, **fields))
    return events, executions


def prefix_evidence(e, markers, symbols, fma, enabled):
    result = {}
    saved, restored = set(), set()
    for kind in ("save", "load"):
        injections = e[f"{kind}-inject"]
        commits = e[f"{kind}-retire"]
        require(enabled or not injections, "Borrowing was disabled")
        injected = {r["sn"]: r for r in injections}
        committed = {r["sn"] for r in commits}
        require(
            len(injected) == len(injections)
            and len(committed) == len(commits)
            and committed <= injected.keys(),
            f"Unmatched {kind} prefix",
        )
        rows = []
        for ret in commits:
            sn, owner = ret["sn"], ret["owner"]
            req = injected[sn]
            require(
                req["bank"] == ret["bank"] == "FPR" and req["owner"] == owner,
                "Wrong prefix bank or owner",
            )
            prefix = one(e["retire"], sn=sn, pc=req["pc"])
            guest = one(e["retire"], sn=owner, pc=req["pc"])
            require(
                prefix["tick"] == ret["tick"] <= guest["tick"],
                "Wrong prefix retirement",
            )
            row = dict(inject=req, retire=ret, owner_retire=guest)
            if kind == "save":
                resident = one(
                    e["save-resident"], sn=sn, owner=owner, phys=req["phys"]
                )
                arch, slot = resident["arch"], resident["addr"]
                require(
                    arch in VALUES
                    and arch not in saved
                    and symbols["prefix_pressure_begin"]
                    <= req["pc"]
                    < symbols["prefix_b_ret"]
                    and req["free"] == 0
                    and sn == owner - 1,
                    "Unexpected B SAVE",
                )
                saved.add(arch)
                row.update(
                    resident=resident,
                    sq=one(e["save-sq"], sn=sn, va=slot, data=VALUES[arch]),
                    release=one(e["borrow-release"], save=sn, owner=owner),
                    issue=one(
                        e["borrow-issue"], owner=owner, phys=req["phys"]
                    ),
                )
                require(
                    row["sq"]["tick"]
                    <= ret["tick"]
                    <= row["release"]["tick"]
                    <= row["issue"]["tick"]
                    <= guest["tick"],
                    "Wrong borrower release order",
                )
            else:
                arch, slot = ret["arch"], ret["addr"]
                index = list(VALUES).index(arch)
                require(
                    owner == fma["sn"]
                    and arch not in restored
                    and req["arch"] == arch
                    and req["addr"] == slot
                    and req["new"]
                    == ret["phys"]
                    == fma["reads"][index]["phys"],
                    "Wrong FMA source mapping",
                )
                restored.add(arch)
                row.update(
                    result=one(
                        e["load-result"],
                        sn=sn,
                        addr=slot,
                        phys=ret["phys"],
                        value=VALUES[arch],
                    ),
                    consumer=one(
                        e["load-consumer"],
                        sn=owner,
                        src=index,
                        phys=ret["phys"],
                    ),
                )
                require(
                    row["result"]["tick"] <= fma["tick"],
                    "FMA executed before recovery",
                )
            require(
                slot == symbols["context_frame"] + 256 + 8 * arch,
                "Wrong trusted slot",
            )
            row["leave"] = one(
                e["slot-commit"],
                sn=markers["leave"]["sn"],
                arch=arch,
                addr=slot,
            )
            rows.append(row)
        result[kind] = dict(
            retired=rows,
            unretired_injections=[
                r for r in injections if r["sn"] not in committed
            ],
        )
    require(saved == restored, "SAVE and LOAD register sets differ")
    return result


def case_result(case, elf, syms, capacity, policy):
    enabled = policy == "on"
    period, config = settings(case, elf, capacity, enabled)
    sim = json.loads((case / "simulation.json").read_text())
    log = (case / "run.log").read_text()
    require(
        sim["process_exit_code"] == 0
        and not sim["timed_out"]
        and "[OK] DASICS register protection: normal" in log.splitlines()
        and "because semi:ADP_Stopped_ApplicationExit." in log,
        f"{case}: guest failed",
    )
    checks = {
        "return_gate": [0],
        "prefix_verify_fcsr": [0x28] * 2,
        "prefix_verify_result": [RESULT] * 2,
    }
    checks.update(
        {
            f"prefix_roi_check_f{arch}": [value] * 2
            for arch, value in VALUES.items()
        }
    )
    path = case / "m5out/trace.gz"
    e, executed = parse_trace(
        path,
        {syms[name] for name in [*checks, "prefix_consumer"]},
        syms["prefix_consumer"],
    )
    internal = {
        r["sn"] for kind in ("save-retire", "load-retire") for r in e[kind]
    }
    # A recovery LOAD retires at the very same PC as the guest FMA.
    require(
        internal == {r["sn"] for r in e["retire"] if r["sn"] % 4},
        "Unidentified retired prefix",
    )
    guest = [r for r in e["retire"] if r["sn"] not in internal]
    marks = {name: one(guest, pc=syms["prefix_" + name]) for name in MARKERS}
    sns = [r["sn"] for r in marks.values()]
    require(
        sns == sorted(sns)
        and marks["roi_start"]["pc"] + 4 == marks["roi_protect"]["pc"],
        "Unexpected marker order",
    )
    protect = e["protect"]
    require(
        len(protect) == 3
        and all(
            r["bank"] == "FPR" and r["sn"] == marks["roi_protect"]["sn"]
            for r in protect
        )
        and {r["arch"] for r in protect} == VALUES.keys(),
        "Wrong protected set",
    )
    fma = executed[marks["consumer"]["sn"]]
    require(
        [r["bits"] for r in fma["reads"] if r["bank"] == "float"]
        == list(VALUES.values())
        and [r["bits"] for r in fma["writes"] if r["bank"] == "float"]
        == [RESULT],
        "Wrong FMA",
    )
    fma["rename"] = one(
        e["consumer-rename"],
        sn=fma["sn"],
        arch=3,
        new=fma["writes"][0]["phys"],
    )
    fma["issue"] = one(e["consumer-issue"], sn=fma["sn"])
    require(
        fma["rename"]["tick"]
        <= fma["issue"]["tick"]
        <= fma["tick"]
        <= marks["consumer"]["tick"],
        "Unexpected FMA pipeline order",
    )
    final_b_write = one(guest, pc=syms["prefix_b_ret"] - 4)
    comparisons = {}
    for name, expected in checks.items():
        branch = executed[one(guest, pc=syms[name])["sn"]]
        require(
            [r["bits"] for r in branch["reads"] if r["bank"] == "int"]
            == expected,
            f"{case}: {name} operands differ",
        )
        comparisons[name] = branch
    prefixes = prefix_evidence(e, marks, syms, fma, enabled)
    if capacity == 48 and enabled:
        require(
            len(prefixes["save"]["retired"]) == 3,
            "48-entry pressure case did not borrow three FPRs",
        )
    cold = {
        kind: one(
            e[kind],
            sn=marks["cold_load"]["sn"],
            pc=syms["prefix_cold_load"],
            addr=syms["prefix_cold_word"],
            size=8,
        )
        for kind in ("send", "response")
    }
    cache = cache_path(
        path,
        {
            "prf_slow_load": syms["prefix_cold_load"],
            "prf_cold_word": syms["prefix_cold_word"],
        },
        cold["send"]["tick"],
        cold["response"]["tick"],
    )
    cold.update({k: cache[k] for k in ("misses", "dram_command_ticks")})

    def cycles(first, last):
        diff, rem = divmod(marks[last]["tick"] - marks[first]["tick"], period)
        require(rem == 0, "Retirement off the CPU clock edge")
        return diff

    summary = dict(
        fp_regs=capacity,
        borrowing=policy,
        saves=len(prefixes["save"]["retired"]),
        loads=len(prefixes["load"]["retired"]),
        to_b_ret_cycles=cycles("roi_start", "b_ret"),
        b_ret_to_fma_cycles=cycles("b_ret", "consumer"),
        to_fma_cycles=cycles("roi_start", "consumer"),
    )
    waits = [w for w in e["load-wait"] if w["sn"] == fma["sn"]]
    evidence = dict(
        summary=summary,
        period=period,
        markers=marks,
        protect=protect,
        fma=fma,
        final_b_write=final_b_write,
        checks=comparisons,
        cold=cold,
        prefixes=prefixes,
        load_wait_first=waits[:1],
        load_wait_last=waits[-1:],
        load_wait_observations=len(waits),
    )
    return (
        summary,
        evidence,
        config,
        [r["pc"] for r in guest],
        sim["command"][0],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    batch = parser.parse_args().batch.resolve()
    elf = batch / "guest.elf"
    with elf.open("rb") as stream:
        image = ELFFile(stream)
        syms = {
            s.name: s["st_value"]
            for s in image.get_section_by_name(".symtab").iter_symbols()
        }
        sec = image.get_section_by_name(".text.trusted")
        offset = syms["prefix_roi_protect"] - sec["sh_addr"]
        require(
            sec.data()[offset : offset + 4] == bytes.fromhex("0b407000"),
            "Expected PROREG.F.I 0x007",
        )
    rows, deltas, evidence = [], [], {}
    reference = None
    for n in (48, 160):
        for policy in ("off", "on"):
            row, ev, cfg, guest, sim = case_result(
                batch / f"fp{n}" / policy, elf, syms, n, policy
            )
            if reference is None:
                reference = cfg, guest, sim
            require(
                reference == (cfg, guest, sim),
                f"fp{n}/{policy}: config, retired guest path or simulator changed",
            )
            ev["retired_guest_instructions"] = len(guest)
            rows.append(row)
            evidence[f"fp{n}/{policy}"] = ev
        off, on = rows[-2:]
        delta = {"fp_regs": n}
        for key in ("to_b_ret_cycles", "b_ret_to_fma_cycles", "to_fma_cycles"):
            saved = off[key] - on[key]
            delta[key + "_saved"] = saved
            delta[key + "_saved_pct"] = round(100 * saved / off[key], 4)
        deltas.append(delta)
    for name, data in (("summary", rows), ("deltas", deltas)):
        write_csv(batch / f"{name}.csv", data, list(data[0]))
    write_json(batch / "evidence.json", evidence)
    for row in deltas:
        print(row)


if __name__ == "__main__":
    main()
