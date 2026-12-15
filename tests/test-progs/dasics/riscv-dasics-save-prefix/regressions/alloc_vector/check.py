# SPDX-License-Identifier: BSD-3-Clause
"""Check each RVV scalar result, its SAVE permission and recovery."""

import configparser
import gzip
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from prefix_trace import (
    RetirementTrace,
    ordered,
    require,
    rob_squash_window,
)
from save_capture import (
    check_capture_permit,
    check_save_data,
)


def load_trace(folder, floating):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(folder / "config.ini")
    cpu = cfg["system.cpu"]
    require(
        cpu.getint("numPhysIntRegs") == 56
        and cpu.getint("numPhysFloatRegs") == (48 if floating else 160)
        and cpu.getint("numROBEntries") == 128
        and cpu.getboolean("dasicsSaveProbe")
        and cfg.getint("system.cpu.isa", "vlen") == 128,
        "Unexpected RVV pressure configuration",
    )
    log = (folder / "guest.log").read_text()
    require(
        "[OK] DASICS register protection: normal" in log
        and "because semi:ADP_Stopped_ApplicationExit." in log,
        f"Guest failed in {folder}",
    )
    symbols = {}
    for line in (folder / "symbols").read_text().splitlines():
        addr, _, name = line.split()
        symbols[name] = int(addr, 16)
    with gzip.open(folder / "events.gz", "rt") as trace:
        entry = f" pc={symbols['trusted_entry']:#x}"
        first = next((line for line in trace if entry in line), "")
        require(first, "Missing trusted entry")
        return RetirementTrace(
            first + trace.read(), symbols, 4, require_capture=True
        )


def check(folder):
    name = folder.name
    floating = name in ("vfmv", "squash")
    squash = name == "squash"
    bank, arch, kind = ("FPR", 3, "float") if floating else ("PRF", 7, "int")
    trace = load_trace(folder, floating)
    one, retired, text = trace.one, trace.retired, trace.text
    pc = trace.pc("borrower")
    asm = (folder / "guest.asm").read_text()
    op = {
        "vmv": "vmv.x.s",
        "vfmv": "vfmv.f.s",
        "squash": "vfmv.f.s",
        "pop": "vcpop.m",
        "first": "vfirst.m",
    }[name.split("_")[0]]
    operands = ("ft3" if floating else "t2") + ",v1"
    if name.endswith(("_mask", "_miss")):
        operands += ",v0.t"
    require(
        re.search(
            rf"^ +{pc[2:]}:\s+[\da-f]+\s+{re.escape(op)}\s+"
            rf"{re.escape(operands)}$",
            asm,
            re.MULTILINE,
        ),
        f"Wrong instruction at {pc}",
    )
    # A prefix shares its guest's PC. Track every event by dynamic owner.
    hit = trace.find(rf"{bank} reject tid=0 sn=(\d+) pc={pc} need=1 free=0\b")
    owner = hit[1]
    consumer = int(owner) + trace.fetch_stride
    if squash:
        require(
            not re.search(rf"PRF retire tid=0 sn=({owner}|{consumer}) ", text),
            "Wrong-path owner or consumer retired",
        )
        split = retired("branch")[1]
        branch = one(
            rf"\[tid:0\] Squashing due to branch mispred PC:{trace.pc('branch')} "
            rf"\[sn:({split})\]"
        )
        require(int(split) < int(owner), "Redirect younger than borrower")
        ordered(hit, branch, retired("redirect"))
    else:
        ordered(hit, retired("borrower", owner), retired("consumer", consumer))
    retired("pass")
    if os.environ.get("LOAN_BASELINE") == "1":
        require(" save-inject " not in text, "Unexpected loan in baseline")
        print(f"PASS {name} baseline owner={owner}")
        return

    require(text.count(" save-inject ") == 1, "Expected one reservation")
    inject = one(
        rf"{bank} save-inject tid=0 sn=(\d+) owner={owner} pc={pc} "
        r"phys=(\d+) gen=(\d+) need=1 free=0\b"
    )
    save, phys, gen = inject.groups()
    protected = one(rf"{bank} protect tid=0 sn={gen} arch=8 phys={phys}\b")
    borrow = one(
        rf"{bank} borrow tid=0 sn={owner} pc={pc} arch={arch} "
        rf"old=(\d+) new={phys} gen={gen}\b"
    )
    ordered(protected, hit, inject, borrow)
    addr = trace.symbols["prefix_save_address"]
    value = trace.symbols["prefix_caller_value"]
    check_save_data(trace, bank, save, phys, pc, addr, value)
    resident = one(
        rf"{bank} save-resident tid=0 sn={save} owner={owner} arch=8 "
        rf"phys={phys} gen={gen} addr={addr:#x}\b"
    )
    check_capture_permit(trace, bank, save, resident)
    grant = one(rf"{bank} borrow-release tid=0 save={save} owner={owner}\b")
    ready = one(
        r"Instruction is ready to issue, putting it onto the ready list, "
        rf"PC \S+ opclass:\d+ \[sn:{owner}\]"
    )
    issue = one(rf"{bank} borrow-issue tid=0 owner={owner} phys={phys}\b")
    answer = trace.symbols["prefix_answer"]
    write = one(
        rf"Execute: Processing PC \S+, \[tid:0\] \[sn:{owner}\]\.\n"
        r"(?:[^\n]*RegFile: Access to vector register [^\n]*\n)+"
        rf"[^\n]*RegFile: Setting {kind} register {phys} to {answer:#x}\b"
    )
    wb = one(rf"Sending instructions to commit, \[sn:{owner}\]")
    # A dispatch stall can leave the consumer out of the IQ until after
    # writeback. Such a consumer observes readiness on insertion.
    insert = one(rf"Adding instruction \[sn:{consumer}\] PC \S+ to the IQ")
    wake = rf"Waking up a dependent instruction, \[sn:{consumer}\]"
    source_ready = one(rf"\[sn:{consumer}\] has 1 ready out of 1 sources")
    if insert.start() < wb.start():
        ordered(insert, wb, one(wake), source_ready)
    else:
        require(not re.search(wake, text), "Late consumer woke twice")
        ordered(wb, insert, source_ready)
    read = one(
        rf"Execute: Processing PC \S+, \[tid:0\] \[sn:{consumer}\]\.\n"
        rf"[^\n]*RegFile: Access to {kind} register {phys},? "
        rf"has data {answer:#x}\b"
    )
    ordered(borrow, grant, ready, issue, write, wb, source_ready, read)
    if squash:
        undo = one(
            rf"{bank} borrow-undo tid=0 sn={owner} arch={arch} "
            rf"phys={phys} restored={borrow[1]} gen={gen}\b"
        )
        cancel = one(
            rf"{bank} save-cancel tid=0 sn={save} owner={owner} "
            rf"phys={phys} gen={gen} boundary={split}\b"
        )
        start, stop = rob_squash_window(trace, branch)
        for sn in (consumer, owner, save):
            victim = trace.find(
                rf"Squashing instruction PC \S+, seq num {sn}\.",
                start,
                stop,
            )
            start = victim.end()
        freed = one(
            rf"{bank} save-free tid=0 sn={save} phys={phys} gen={gen}\b"
        )
        ordered(read, undo, cancel, freed, retired("redirect"))
        require(
            f"{bank} save-retire tid=0 sn={save} " not in text, "SAVE retired"
        )
    else:
        saved = one(rf"{bank} save-retire tid=0 sn={save} owner={owner}\b")
        ordered(issue, saved, retired("borrower", owner))
    load = one(
        rf"{bank} load-inject tid=0 sn=(\d+) owner=(\d+) "
        rf"pc={trace.pc('first_read')} arch=8 new=(\d+) addr={addr:#x}\b"
    )
    result = one(
        rf"{bank} load-result tid=0 sn={load[1]} phys={load[3]} "
        rf"addr={addr:#x} value={value:#x}\b"
    )
    ordered(load, result, retired("first_read", load[2]), retired("pass"))

    def tick(event):
        start = text.rfind("\n", 0, event.start()) + 1
        return int(text[start : text.index(":", start)])

    require(
        tick(source_ready) == max(tick(insert), tick(wb)),
        "Consumer readiness did not match dispatch and writeback",
    )
    print(
        f"PASS {name} {bank} SAVE={save} owner={owner} P{phys} "
        f"grant={tick(grant)} issue={tick(issue)} wb={tick(wb)} "
        f"answer={answer:#x} LOAD={load[1]} restored={value:#x}"
    )


if __name__ == "__main__":
    check(Path(sys.argv[1]))
