# SPDX-License-Identifier: BSD-3-Clause
"""Check one link-register allocation, its redirect and caller recovery."""

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from alloc_compute.check import load_trace
from prefix_trace import (
    ordered,
    require,
    rob_squash_window,
)
from save_capture import (
    check_capture_permit,
    check_save_data,
)


def check_encoding(events, folder):
    pc = events.symbols["prefix_borrower"]
    target = events.symbols["prefix_consumer"]
    link = events.symbols["prefix_link"]
    name = folder.name
    op, size, rd = {
        "jal": (rf"jal\s+t2,{target:x}\b", 4, 7),
        "jalr": (r"jalr\s+ra,0\(ra\)", 4, 1),
        "cjalr": (r"c\.jalr\s+a5\b", 2, 1),
    }[name]
    require(link == pc + size, "The link address has the wrong offset")
    require(
        re.search(
            rf"(?m)^\s*{pc:x}:\s+[a-f0-9]{{{2 * size}}}\s+{op}",
            (folder / "guest.asm").read_text(),
        ),
        "Wrong jump encoding or operands",
    )
    return rd, link


def check_redirect(events, owner, save, write):
    """The indirect jump resolves after the fall-through enters the ROB."""
    pc, one = events.pc, events.one
    wrong = one(
        rf"\[tid:0\] \[sn:(\d+)\] Inserting PC \({pc('link')}=>\S+ into ROB\."
    )
    require(int(wrong[1]) > int(owner), "Expected a younger wrong path")
    redirect = one(
        rf"\[sn:{owner}\] Execute: Redirecting fetch to PC: "
        rf"\({pc('borrower')}=>{pc('consumer')}\)"
    )
    branch = one(
        rf"\[tid:0\] Squashing due to branch mispred PC:{pc('borrower')} "
        rf"\[sn:({owner})\]"
    )
    start, stop = rob_squash_window(events, branch)
    squashed = events.find(
        rf"Squashing instruction PC \({pc('link')}=>\S+, seq num {wrong[1]}\.",
        start,
        stop,
    )
    ordered(wrong, write, redirect, branch, squashed)
    require(
        not re.search(
            rf"PRF (?:save-cancel tid=0 sn={save}|"
            rf"borrow-undo tid=0 sn={owner})\b",
            events.text,
        ),
        "Redirect canceled the surviving jump or its SAVE",
    )


def check_loan(events, name, prev, rd, link):
    text = events.text
    one, pc, retired = events.one, events.pc, events.retired

    def tick(event):
        start = text.rfind("\n", 0, event.start()) + 1
        return int(text[start : text.index(":", start)])

    require(text.count(" save-inject ") == 1, "Expected exactly one SAVE")
    inject = one(
        rf"PRF save-inject tid=0 sn=(\d+) owner=(\d+) pc={pc('borrower')} "
        r"phys=(\d+) gen=(\d+) need=1 free=0\b"
    )
    save, owner, phys, gen = inject.groups()
    protect = one(rf"PRF protect tid=0 sn={gen} arch=8 phys={phys}\b")
    borrow = one(
        rf"PRF borrow tid=0 sn={owner} pc={pc('borrower')} arch={rd} "
        rf"old=(\d+) new={phys} gen={gen}\b"
    )
    ordered(protect, prev, inject, borrow)
    require(borrow[1] != phys, "The old link mapping aliases the loan")

    addr = events.symbols["prefix_save_address"]
    value = events.symbols["prefix_caller_value"]
    resident = one(
        rf"PRF save-resident tid=0 sn={save} owner={owner} arch=8 "
        rf"phys={phys} gen={gen} addr={addr:#x}\b"
    )
    sq = check_save_data(
        events, "PRF", save, phys, pc("borrower"), addr, value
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
    issue = one(rf"PRF borrow-issue tid=0 owner={owner} phys={phys}\b")
    execute = one(rf"Execute: Processing PC \S+, \[tid:0\] \[sn:{owner}\]\.")
    wb = one(
        rf"Sending instructions to commit, \[sn:{owner}\] PC "
        rf"\({pc('borrower')}=>{pc('consumer')}\)"
    )
    write = events.find(
        rf"RegFile: Setting int register {phys} to {link:#x}\b",
        execute.end(),
        wb.start(),
    )
    ordered(resident, grant, ready, issue, execute, write, wb)
    saved = one(rf"PRF save-retire tid=0 sn={save} owner={owner}\b")
    jump = retired("borrower", owner)
    ordered(sq, saved, jump)
    if name == "jalr":
        require(grant[1] == "0", "Old ra should still be pending at grant")
        require(prev[1] == borrow[1], "JALR did not replace the delayed ra")
        wake = one(rf"Waking up a dependent instruction, \[sn:{owner}\]")
        ordered(grant, wake, ready)
        require(tick(grant) < tick(wake), "Missing permit-first interval")
        target = events.symbols["prefix_consumer"] | 1
        events.find(
            rf"RegFile: Access to int register {prev[1]}, "
            rf"has data {target:#x}\b",
            execute.end(),
            write.start(),
        )
        check_redirect(events, owner, save, write)
    else:
        wait = one(rf"PRF borrow-wait tid=0 owner={owner} operands_ready=1\b")
        ordered(wait, grant)
        require(grant[1] == "1", "Jump operands were not ready at grant")
        require(tick(issue) < tick(saved), "Missed early issue")

    consumer = retired("consumer")
    used = one(
        rf"Execute: Processing PC \S+, \[tid:0\] \[sn:{consumer[1]}\]\.\n"
        rf"[^\n]*RegFile: Access to int register {phys}, has data {link:#x}\b"
    )
    ordered(wb, used, consumer)
    load = one(
        rf"PRF load-inject tid=0 sn=(\d+) owner=(\d+) pc={pc('first_read')} "
        rf"arch=8 new=(\d+) addr={addr:#x}\b"
    )
    result = one(
        rf"PRF load-result tid=0 sn={load[1]} phys={load[3]} "
        rf"addr={addr:#x} value={value:#x}\b"
    )
    ordered(load, result, retired("first_read", load[2]), retired("pass"))
    ordered(jump, consumer, retired("leave"), retired("first_read", load[2]))
    print(
        f"PASS {name} SAVE={save} owner={owner} P{borrow[1]}->P{phys} "
        f"link={link:#x} grant={tick(grant)} issue={tick(issue)} "
        f"wb={tick(wb)} SAVE_retire={tick(saved)}"
    )


def check(folder):
    events = load_trace(folder)
    rd, link = check_encoding(events, folder)
    text = events.text
    one, pc, retired = events.one, events.pc, events.retired
    last = retired("last_write")[1]
    prev = one(
        rf"PRF rename tid=0 sn={last} pc={pc('last_write')} "
        r"arch=\d+ old=\d+ new=(\d+) free=0\b"
    )
    require(
        not re.search(rf"PRF retire tid=0 sn=\d+ pc={pc('link')}\b", text),
        "Wrong-path fall-through retired",
    )
    if os.environ.get("LOAN_BASELINE") == "1":
        owner = retired("borrower")[1]
        miss = events.find(
            rf"PRF reject tid=0 sn={owner} pc={pc('borrower')} need=1 free=0\b"
        )
        normal = one(
            rf"PRF rename tid=0 sn={owner} pc={pc('borrower')} arch={rd} "
        )
        ordered(
            prev, miss, normal, retired("borrower", owner), retired("pass")
        )
        require(" save-inject " not in text, "Baseline unexpectedly borrowed")
        print(f"PASS baseline {folder.name} owner={owner}")
        return
    check_loan(events, folder.name, prev, rd, link)


if __name__ == "__main__":
    check(Path(sys.argv[1]))
