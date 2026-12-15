# SPDX-License-Identifier: BSD-3-Clause
"""Check excluded borrowers, discarded results and ordinary GPR priority."""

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

VSET_ZERO = {"vsetvl", "vsetvli", "vsetivli"}
NO_GPR = {"jal", "jalr", "jr", "vector"} | VSET_ZERO
MNEMONICS = {
    "amo": "amoadd.d",
    "csr": "csrrs",
    "gate": ".word",
    "jr": "c.jr",
    "lr": "lr.d",
    "sc": "sc.d",
    "vector": "vmv.s.x",
    "vset_free": "vsetvli",
}


def check(folder):
    case = folder.name
    log = (folder / "run.log").read_text()
    require("[OK] DASICS register protection: normal" in log, "Guest failed")
    symbols = {}
    for line in (folder / "symbols").read_text().splitlines():
        addr, _, name = line.split()
        symbols[name] = int(addr, 16)
    with gzip.open(folder / "events.gz", "rt") as f:
        trace = RetirementTrace(f.read(), symbols, 4)
    text = trace.text
    pc = trace.pc("target")
    mnemonic = MNEMONICS.get(case, case)
    asm = (folder / "guest.asm").read_text()
    encoding = re.search(
        rf"^\s*{pc[2:]}:\s+(\w+)\s+{re.escape(mnemonic)}\s+", asm, re.M
    )
    require(encoding, f"Missing {mnemonic} at {pc}")
    if case == "gate":
        require(int(encoding[1], 16) == 0x7908B, "Expected DASICSCALL.JR")
    if case in VSET_ZERO or case == "vset_free":
        rd = (int(encoding[1], 16) >> 7) & 31
        require(rd == (7 if case == "vset_free" else 0), "Wrong vset rd")

    target = trace.retired("target")
    sn = target[1]
    protected = trace.one(r"PRF protect tid=0 sn=\d+ arch=8 phys=(\d+)\b")
    held = trace.one(rf"PRF hold tid=0 sn=\d+ arch=8 phys={protected[1]}\b")
    last = trace.retired("last_write")[1]
    spare = int(case == "vset_free")
    pressure = trace.one(
        rf"PRF rename tid=0 sn={last} pc={trace.pc('last_write')} "
        rf"arch=7 old=\d+ new=(\d+) free={spare}\b"
    )
    attempt = trace.find(
        rf"Processing instruction \[sn:{sn}\] with PC \({pc}=>"
    )
    ordered(protected, held, pressure, attempt, target, trace.retired("leave"))
    require(
        not re.search(
            r"(?:Enqueue|Dequeue) integer",
            text[pressure.end() : attempt.start()],
        ),
        "The integer free list changed before the target",
    )
    require(" save-inject " not in text, "Unexpected SAVE under pressure")
    if case in NO_GPR:
        require(
            not re.search(
                rf"PRF (rename|reject|borrow) tid=0 sn={sn}\b", text
            ),
            "Instruction without a GPR destination requested a GPR",
        )
        if case == "vector":
            # PRF reject does not cover vector destinations. Require a real
            # allocation stall and a subsequent vector mapping for this SN.
            stalled = trace.find(
                rf"Processing instruction \[sn:{sn}\] with PC \({pc}=>"
                r"[^\n]*\n[^\n]*Blocking due to +lack of free physical"
            )
            mapped = trace.find(
                r"Renaming arch reg 2 \(vector\) to physical reg \d+ "
                rf"[^\n]*\n[^\n]*\[sn:{sn}\] Adding instruction to history",
                stalled.end(),
                target.start(),
            )
            ordered(stalled, mapped, target)
    elif case == "vset_free":
        require(f"PRF reject tid=0 sn={sn} " not in text, "Spurious stall")
        allocated = trace.one(
            rf"PRF rename tid=0 sn={sn} pc={pc} arch=7 "
            rf"old={pressure[1]} new=(\d+) free=0\b"
        )
        require(allocated[1] != protected[1], "Consumed the protected GPR")
        pop = trace.find(
            rf"Dequeue integer P{allocated[1]}\b",
            attempt.end(),
            allocated.start(),
        )
        ordered(attempt, pop, allocated, target)
    else:
        # Explicitly distinguish failed normal allocation with a held
        # register from a run that never reached the admission decision.
        wait = trace.find(
            rf"regwait tid=0 sn={sn} pc={pc} op=\S+ bank=int "
            r"path=dest need=1 free=0 held=1\b"
        )
        dest = 1 if case == "gate" else 7
        allocated = trace.one(
            rf"PRF rename tid=0 sn={sn} pc={pc} arch={dest} "
            r"old=\d+ new=(\d+) "
        )
        pop = trace.find(
            rf"Dequeue integer P{allocated[1]}\b",
            wait.end(),
            allocated.start(),
        )
        ordered(attempt, wait, pop, allocated, target)
    print(f"PASS {case} PC={pc} sn={sn} free={spare} saves=0")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
