# SPDX-License-Identifier: BSD-3-Clause
"""Check committed and discarded vector configuration changes on O3."""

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
)


def tick(event):
    text = event.string
    start = text.rfind("\n", 0, event.start()) + 1
    return int(text[start : text.index(":", start)])


def check(folder):
    case = folder.parent
    name, mode = case.name.split("-")
    vector = name != "control"
    wrong = mode == "1"
    pressure = folder.name == "pressure"
    baseline = os.environ.get("LOAN_BASELINE") == "1"
    loan = pressure and (not vector or not baseline)
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(folder / "config.ini")
    cpu = cfg["system.cpu"]
    require(
        cpu.getint("numPhysIntRegs") == (56 if pressure else 128)
        and cpu.getint("numROBEntries") == (128 if pressure else 96)
        and cpu.getboolean("dasicsSaveProbe") == pressure,
        "Unexpected pressure profile",
    )
    symbols = {}
    for row in (case / "symbols").read_text().splitlines():
        addr, _, label = row.split()
        symbols[label] = int(addr, 16)
    pc = hex(symbols["probe_target"])
    branch_pc = hex(symbols["probe_branch"])
    read_pc = hex(symbols["probe_read"])
    op = name if vector else "addi"
    require(
        re.search(
            rf"^\s*{pc[2:]}:\s+[0-9a-f]{{8}}\s+{op}\s+t2,",
            (case / "guest.asm").read_text(),
            re.M,
        ),
        "Unexpected target instruction",
    )

    with gzip.open(folder / "events.gz", "rt") as f:
        text = f.read()
    trace = RetirementTrace(text, symbols, 4)
    one = trace.one
    setting = r"Setting MiscReg VSTART \(\d+\) to "
    reading = r"Reading MiscReg VSTART \(\d+\): "
    seed = one(setting + r"0x1\.")
    reads = list(re.finditer(reading + r"(\w+)\.", text[seed.end() :]))
    expected = 0 if vector and not wrong else 1
    values = [int(r[1], 0) for r in reads]
    require(
        values == [1, expected],
        f"VSTART reads {values}, expected 1 then {expected}",
    )
    last = one(rf"PRF retire tid=0 sn=\d+ pc={read_pc}\b")
    require(
        seed.end() + reads[-1].end() < last.start(),
        "Observed VSTART after the read retired",
    )
    branch = None
    if wrong:
        branch = one(
            rf"Squashing due to branch mispred PC:{branch_pc} \[sn:(\d+)\]"
        )
        require(
            branch.end() < seed.end() + reads[-1].start(),
            "Read before redirect",
        )
        require(
            not re.search(rf"PRF retire tid=0 sn=\d+ pc={pc}\b", text),
            "Wrong-path operation retired",
        )

    if pressure:
        reject = trace.find(
            rf"PRF reject tid=0 sn=(\d+) pc={pc} need=1 free=0\b"
        )
        owner = reject[1]
    else:
        owner = one(rf"PRF rename tid=0 sn=(\d+) pc={pc} arch=7 ")[1]

    require(text.count(" save-inject ") == int(loan), "Wrong SAVE count")
    if loan:
        inject = one(
            rf"PRF save-inject tid=0 sn=(\d+) owner={owner} pc={pc} "
            r"phys=(\d+) gen=(\d+) need=1 free=0\b"
        )
        save, phys, gen = inject.groups()
        hold = one(rf"PRF hold tid=0 sn=\d+ arch=8 phys={phys}\b")
        borrow = one(
            rf"PRF borrow tid=0 sn={owner} pc={pc} arch=7 old=(\d+) new={phys} gen={gen}\b"
        )
        resident = one(
            rf"PRF save-resident tid=0 sn={save} owner={owner} arch=8 phys={phys} gen={gen}\b"
        )
        grant = one(rf"PRF borrow-release tid=0 save={save} owner={owner}\b")
        issue = one(rf"PRF borrow-issue tid=0 owner={owner} phys={phys}\b")
        ordered(hold, reject, inject, borrow, resident, grant, issue)
        if wrong:
            undo = one(
                rf"PRF borrow-undo tid=0 sn={owner} arch=7 phys={phys} restored={borrow[1]} gen={gen}\b"
            )
            cancel = one(
                rf"PRF save-cancel tid=0 sn={save} owner={owner} phys={phys} gen={gen} boundary={branch[1]}\b"
            )
            ordered(
                branch,
                undo,
                cancel,
                one(rf"PRF save-free tid=0 sn={save} phys={phys}\b"),
            )
        else:
            ordered(
                issue, one(rf"PRF save-retire tid=0 sn={save} owner={owner}\b")
            )
        load = one(
            r"PRF load-inject tid=0 sn=(\d+) owner=\d+ pc=\S+ arch=8 new=(\d+) addr=(\S+) "
        )
        result = one(
            rf"PRF load-result tid=0 sn={load[1]} phys={load[2]} addr={load[3]} value=0x401\b"
        )
        ordered(load, result)

    clears = list(re.compile(setting + r"0\.").finditer(text, seed.end()))
    require(
        len(clears) == int(vector and not wrong), "Unexpected VSTART reset"
    )
    # Before admission was extended, pressure could block the wrong-path
    # vset until squash. Such a case is not evidence of execution rollback.
    if wrong and pressure and not loan:
        ordered(reject, branch)
        require(
            not re.search(rf"PRF rename tid=0 sn={owner}\b", text),
            "Expected squash before allocation",
        )
    else:
        execute = one(
            rf"Execute: Processing PC \({pc}=>\S+, \[tid:0\] \[sn:{owner}\]\."
        )
        wb = one(rf"Sending instructions to commit, \[sn:{owner}\]")
        ordered(seed, execute, wb)
        if loan:
            ordered(issue, execute)
        if wrong:
            squashed = one(
                rf"Squashing instruction PC \({pc}=>\S+, seq num {owner}\."
            )
            ordered(wb, branch, squashed, last)
        else:
            retired = one(rf"PRF retire tid=0 sn={owner} pc={pc}\b")
            ordered(wb, retired, last)
            if vector:
                ordered(retired, clears[0], last)
                require(
                    tick(retired) == tick(clears[0]),
                    "Reset outside retirement",
                )

    log = folder.with_suffix(".log").read_text()
    require("[OK] DASICS register protection: normal" in log, "Guest failed")
    print(
        f"PASS {case.name}/{folder.name} owner={owner} loan={int(loan)} VSTART={values}"
    )


if __name__ == "__main__":
    check(Path(sys.argv[1]))
