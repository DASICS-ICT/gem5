# SPDX-License-Identifier: BSD-3-Clause
"""Join a scalar computation to its SAVE, IQ grant and dependent read."""

import configparser
import gzip
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from prefix_trace import (
    RetirementTrace,
    ordered,
    require,
)
from save_capture import (
    check_capture_permit,
    check_save_data,
)


def load_trace(folder):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(folder / "config.ini")
    cpu = cfg["system.cpu"]
    require(
        cpu.getint("numPhysIntRegs") == 56
        and cpu.getint("numPhysFloatRegs") == 160
        and cpu.getint("numROBEntries") == 128
        and cpu.getboolean("dasicsSaveProbe"),
        "Expected the scalar register-pressure configuration",
    )
    log = (folder / "run.log").read_text()
    require(
        "[OK] DASICS register protection: normal" in log
        and "because semi:ADP_Stopped_ApplicationExit." in log,
        f"Guest failed in {folder}",
    )
    sym = {}
    for line in (folder / "symbols").read_text().splitlines():
        addr, _, name = line.split()
        sym[name] = int(addr, 16)
    with gzip.open(folder / "events.gz", "rt") as trace:
        entry = f" pc={sym['trusted_entry']:#x}"
        first = next((line for line in trace if entry in line), "")
        require(first, "Missing trusted entry")
        return RetirementTrace(
            first + trace.read(), sym, 4, require_capture=True
        )


def check(folder):
    events = load_trace(folder)
    one, pc, retired = events.one, events.pc, events.retired
    text = events.text

    def tick(event):
        start = text.rfind("\n", 0, event.start()) + 1
        return int(text[start : text.index(":", start)])

    last = retired("last_write")[1]
    discard = retired("discard")[1]
    consumer = retired("consumer")[1]
    # Prefix and guest share a PC. Identify the retired guest by owner.
    first = one(r"PRF load-inject tid=0 sn=\d+ owner=(\d+) ")[1]
    prev = one(
        rf"PRF rename tid=0 sn={last} pc={pc('last_write')} arch=7 "
        r"old=\d+ new=(\d+) free=0\b"
    )
    require(
        not re.search(
            rf"PRF (?:rename|borrow|reject) tid=0 sn={discard}\b", text
        ),
        "The discarded x0 write allocated or stalled on a GPR",
    )
    require(text.count(" save-inject ") == 1, "Expected one SAVE")
    inject = one(
        rf"PRF save-inject tid=0 sn=(\d+) owner=(\d+) pc={pc('borrower')} "
        r"phys=(\d+) gen=(\d+) need=1 free=0\b"
    )
    save, owner, phys, gen = inject.groups()
    protect = one(rf"PRF protect tid=0 sn={gen} arch=8 phys={phys}\b")
    borrow = one(
        rf"PRF borrow tid=0 sn={owner} pc={pc('borrower')} arch=7 "
        rf"old={prev[1]} new={phys} gen={gen}\b"
    )
    ordered(protect, prev, inject, borrow)
    require(prev[1] != phys, "Borrowed register aliases the old destination")

    addr = events.symbols["prefix_save_address"]
    value = events.symbols["prefix_caller_value"]
    sq = check_save_data(
        events, "PRF", save, phys, pc("borrower"), addr, value
    )
    resident = one(
        rf"PRF save-resident tid=0 sn={save} owner={owner} arch=8 "
        rf"phys={phys} gen={gen} addr={addr:#x}\b"
    )
    check_capture_permit(events, "PRF", save, resident)
    grant = one(
        rf"PRF borrow-release tid=0 save={save} owner={owner} "
        r"operands_ready=([01])\b"
    )
    ready = one(
        r"Instruction is ready to issue, putting it onto the ready list, "
        rf"PC \S+ opclass:\d+ \[sn:{owner}\]"
    )
    issued = one(rf"PRF borrow-issue tid=0 owner={owner} phys={phys}\b")
    saved = one(rf"PRF save-retire tid=0 sn={save} owner={owner}\b")
    ordered(resident, grant, ready, issued)
    ordered(grant, saved, retired("borrower", owner))
    ordered(sq, saved)
    if folder.name.startswith("f"):
        require(grant[1] == "0", "The divide chain did not delay the source")
        wake = one(rf"Waking up a dependent instruction, \[sn:{owner}\]")
        ordered(grant, wake, ready)
        require(tick(grant) < tick(wake), "Missing permit-first interval")
    elif folder.name != "mulw":
        # MULW reads the preceding t2 write, so its timing is not prescribed.
        wait = one(rf"PRF borrow-wait tid=0 owner={owner} operands_ready=1\b")
        ordered(wait, grant)
        require(grant[1] == "1", "Expected independent GPR sources")
        require(tick(issued) < tick(saved), "Missed early issue")

    answer = events.symbols["answer"]
    write = events.find(
        rf"RegFile: Setting int register {phys} to {answer:#x}\b",
        issued.end(),
    )
    wb = one(rf"Sending instructions to commit, \[sn:{owner}\]")
    used = one(rf"Waking up a dependent instruction, \[sn:{consumer}\]")
    events.find(
        rf"Setting Destination Register {phys} \(integer\)", used.end()
    )
    read = one(
        rf"Execute: Processing PC \S+, \[tid:0\] \[sn:{consumer}\]\.\n"
        rf"[^\n]*RegFile: Access to int register {phys}, "
        rf"has data {answer:#x}\b"
    )
    ordered(issued, write, wb, used, read)
    require(tick(wb) == tick(used), "Consumer woke outside writeback")

    load = one(
        rf"PRF load-inject tid=0 sn=(\d+) owner={first} "
        rf"pc={pc('first_read')} arch=8 new=(\d+) addr={addr:#x}\b"
    )
    result = one(
        rf"PRF load-result tid=0 sn={load[1]} phys={load[2]} "
        rf"addr={addr:#x} value={value:#x}\b"
    )
    ordered(load, result, retired("first_read", first), retired("pass"))
    print(
        f"PASS {folder.name} SAVE={save} owner={owner} P{phys} "
        f"operands_ready={grant[1]} grant={tick(grant)} "
        f"issue={tick(issued)} wb={tick(wb)} SAVE_retire={tick(saved)}"
    )


if __name__ == "__main__":
    check(Path(sys.argv[1]))
