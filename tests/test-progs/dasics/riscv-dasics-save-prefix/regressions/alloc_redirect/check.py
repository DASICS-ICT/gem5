# SPDX-License-Identifier: BSD-3-Clause
"""Match a borrowed FLD, its SAVE, rollback and the caller's recovery."""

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


def check_late_response(trace, owner, phys, pc, issue, undo, freed):
    """Bind the old response and the committed read to the reused FPR."""
    sent = trace.one(
        rf"PRF send tid=0 sn={owner} pc={pc} addr=(0x\w+) size=8\b"
    )
    dropped = trace.one(
        rf"(\d+): \S+: FPR borrow-drop-response tid=0 sn={owner} "
        rf"phys={phys} addr={sent[1]}\b"
    )
    binding = trace.one(
        rf"FPR rename tid=0 sn=(\d+) pc={trace.symbols['correct_path']:#x} "
        rf"arch=3 old=\d+ new={phys}\b"
    )
    write = trace.one(
        rf"Execute: Processing PC \S+, \[tid:0\] \[sn:{binding[1]}\]\.\n"
        r"[^\n]*RegFile: Access to int register \d+, has data 0x233\n"
        rf"(\d+): \S+: RegFile: Setting float register {phys} to 0x233\b",
    )
    # Check the actual operand read, not retirement of the comparison.
    read = trace.find(
        r"Execute: Processing PC \S+, \[tid:0\] \[sn:(\d+)\]\.\n"
        rf"(\d+): \S+: RegFile: Access to float register {phys} "
        r"has data 0x233\b",
        write.end(),
    )
    ticks = int(write[1]), int(dropped[1]), int(read[2])
    require(
        ticks[0] < ticks[1] < ticks[2],
        f"P{phys}: expected reuse < drop < readback, got {ticks} ticks",
    )
    retired = trace.retired("readback", read[1])
    ordered(issue, sent, undo, freed, binding, write, dropped, read, retired)
    require(
        not re.search(
            rf"RegFile: Setting float register {phys}\b",
            trace.text[write.end() : read.start()],
        ),
        f"P{phys} overwritten between reuse and readback",
    )
    require(f"PRF response tid=0 sn={owner} " not in trace.text, "Stale WB")
    print(
        f"P{phys} reuse={ticks[0]} drop={ticks[1]} readback={ticks[2]} "
        f"owner={owner} reader={read[1]} value=0x233"
    )


def check(directory):
    mode = directory.name
    symbols = {
        name: int(value, 16)
        for value, _, name in (
            line.split()
            for line in (directory / "symbols").read_text().splitlines()
        )
    }
    log = (directory / "guest.log").read_text()
    require("[OK] DASICS register protection:" in log, f"{mode}: guest failed")
    require(
        "because semi:ADP_Stopped_ApplicationExit." in log, "No guest exit"
    )
    with gzip.open(directory / "events.gz", "rt") as file:
        text = file.read()
    trace = RetirementTrace(text, symbols, 4, require_capture=True)
    one = trace.one
    pc = hex(symbols["owner_load"])
    inject = one(
        rf"FPR save-inject tid=0 sn=(\d+) owner=(\d+) pc={pc} "
        r"phys=(\d+) gen=(\d+) need=1 free=0\b"
    )
    save, owner, phys, gen = inject.groups()
    require(text.count(" save-inject ") == 1, "Repeated reservation")
    capture = one(rf"FPR save-capture tid=0 sn={save} sq=\d+ data=0x456\b")
    resident = one(
        rf"FPR save-resident tid=0 sn={save} owner={owner} arch=8 "
        rf"phys={phys} gen={gen} addr=(0x\w+)"
    )
    wait = one(rf"FPR borrow-wait tid=0 owner={owner} ")
    grant = one(rf"FPR borrow-release tid=0 save={save} owner={owner} ")
    issues = list(
        re.finditer(
            rf"FPR borrow-issue tid=0 owner={owner} phys={phys}\b", text
        )
    )
    require(len(issues) == (2 if mode == "page" else 1), "Issue count")
    issue = issues[0]
    if mode == "page":
        execute = trace.find(
            rf"Executing load PC \S+, \[sn:{owner}\]", issue.end()
        )
        deferred = trace.find(
            "Execute: Delayed translation, deferring load.", execute.end()
        )
        ordered(execute, deferred, issues[1])
    ordered(inject, capture, resident, grant, issue)
    ordered(wait, grant)
    restore = one(
        rf"FPR load-inject tid=0 sn=(\d+) owner=(\d+) "
        rf"pc={symbols['restore']:#x} arch=8 new=(\d+) addr={resident[1]}\b"
    )
    load = one(
        rf"FPR load-result tid=0 sn={restore[1]} phys={restore[3]} "
        rf"addr={resident[1]} value=0x456\b"
    )
    ordered(restore, load, one(rf"FPR load-retire tid=0 sn={restore[1]} "))
    if mode == "late":
        retired = one(rf"FPR save-retire tid=0 sn={save} owner={owner}\b")
        ordered(retired, wait, issue, one(rf"PRF retire tid=0 sn={owner} "))
    else:
        undo = one(
            rf"FPR borrow-undo tid=0 sn={owner} arch=3 phys={phys} "
            rf"restored=\d+ gen={gen} "
        )
        freed = one(rf"FPR save-free tid=0 sn={save} phys={phys} gen={gen}\b")
        ordered(issue, undo, restore)
        ordered(issue, freed, restore)
        require(f"PRF retire tid=0 sn={owner} " not in text, "Owner retired")
        # The guest places a dependent FMV directly after FLD. Distinguish
        # a speculative consumer from the one fetched after the redirect.
        consumer = int(owner) + trace.fetch_stride
        require(
            f"PRF retire tid=0 sn={consumer} " not in text,
            "Younger consumer retired across the redirect",
        )
        wake = rf"Waking up a dependent instruction, \[sn:{consumer}\]"
        if mode == "branch":
            one(rf"FPR save-cancel tid=0 sn={save} owner={owner} ")
            check_late_response(trace, owner, phys, pc, issue, undo, freed)
        else:
            one(rf"FPR save-retire tid=0 sn={save} owner={owner}\b")
            if mode == "order":
                violation = one(
                    r"Memory violation, squashing violator and younger "
                    rf"insts, PC: \S+ \[sn:{owner}\]"
                )
                refetch = one(
                    rf"PRF retire tid=0 sn=((?!{save}\b)\d+) pc={pc}\b"
                )
                require(int(refetch[1]) > int(owner), "Missing new identity")
                stale = one(
                    rf"RegFile: Setting float register {phys} to 0x123\b"
                )
                correct = one(
                    rf"RegFile: Setting float register {phys} to 0x321\b"
                )
                ordered(
                    issue, stale, one(wake), violation, undo, correct, refetch
                )
                user = one(
                    rf"PRF retire tid=0 sn=(\d+) pc={symbols['consumer']:#x}\b"
                )
                ordered(refetch, user)
            else:
                fault = one(
                    rf"\[sn:{owner}\] Committing instruction with fault"
                )
                ordered(issues[-1], fault, undo)
                require(not re.search(wake, text), "Fault woke a consumer")
                require(
                    not re.search(
                        rf"RegFile: Setting float register {phys} ",
                        text[issue.end() : undo.start()],
                    ),
                    "Faulting load wrote the register file",
                )
                require(
                    f"PRF response tid=0 sn={owner} " not in text,
                    "Unexpected response on fault",
                )
    print(f"PASS {mode} SAVE={save} owner={owner} P{phys} LOAD={restore[1]}")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
