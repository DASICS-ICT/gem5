# SPDX-License-Identifier: BSD-3-Clause
"""Follow an uncommitted JAL and its SAVE through rollback and recovery."""

import gzip
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from check_prefix import check_pair_squash
from check_retain_squash import check_retained_write
from prefix_trace import (
    RetirementTrace,
    ordered,
    require,
)
from save_capture import check_capture_permit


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
    require("[OK] DASICS register protection: normal" in log, "Guest failed")
    require("because semi:ADP_Stopped_ApplicationExit." in log, "No exit")
    with gzip.open(directory / "events.gz", "rt") as file:
        text = file.read()
    trace = RetirementTrace(text, symbols, 4, require_capture=True)
    pc, one = trace.pc, trace.one
    target = pc("owner")
    link = hex(symbols["prefix_owner"] + 4)
    slot, value = pc("save_address"), pc("caller_value")
    require(
        re.search(
            rf" {target[2:]}:\s+[0-9a-f]{{8}}\s+jal\s+t4,"
            rf"{pc('consumer')[2:]}\b",
            (directory / "guest.asm").read_text(),
        ),
        "Expected a 32-bit JAL t4 targeting the dependent FMV",
    )
    inject = one(
        rf"PRF save-inject tid=0 sn=(\d+) owner=(\d+) pc={target} "
        r"phys=(\d+) gen=(\d+) need=1 free=0\b"
    )
    save, owner, phys, gen = inject.groups()
    protect = one(rf"PRF protect tid=0 sn={gen} arch=8 phys={phys}\b")
    hold = one(rf"PRF hold tid=0 sn=\d+ arch=8 phys={phys}\b")
    borrow = one(
        rf"PRF borrow tid=0 sn={owner} pc={target} arch=29 "
        rf"old=(\d+) new={phys} gen={gen}\b"
    )
    old = borrow[1]
    wait = one(rf"PRF borrow-wait tid=0 owner={owner} operands_ready=1\b")
    user = one(rf"FPR rename tid=0 sn=(\d+) pc={pc('consumer')} arch=3 ")
    queued = one(rf"Adding instruction \[sn:{user[1]}\] PC \S+ to the IQ\.")
    undo = one(
        rf"PRF borrow-undo tid=0 sn={owner} arch=29 phys={phys} "
        rf"restored={old} gen={gen}\b"
    )
    ordered(protect, hold, inject, borrow, wait, undo)
    ordered(borrow, user, queued, undo)
    require(int(user[1]) > int(owner), "Consumer older than JAL")
    require(
        not re.search(rf"PRF retire tid=0 sn=(?:{owner}|{user[1]})\b", text),
        "Squashed link or dependent FMV retired",
    )
    issue = rf"PRF borrow-issue tid=0 owner={owner} phys={phys}\b"
    write = rf"RegFile: Setting int register {phys} to "
    wake = rf"Waking up a dependent instruction, \[sn:{user[1]}\]"
    consume = rf"Execute: Processing PC \S+, \[tid:0\] \[sn:{user[1]}\]\."
    if mode != "after":
        require(
            not re.search(write, text[hold.end() : undo.start()]),
            "Discarded link wrote the protected physical register",
        )
        require(
            not re.search(rf"{wake}|{consume}", text),
            "Discarded link woke or executed a consumer",
        )

    if mode != "denied":
        branch = one(
            rf"Squashing due to branch mispred PC:{pc('branch')} "
            r"\[sn:(\d+)\]"
        )
        require(trace.retired("branch")[1] == branch[1], "Wrong branch")
        check_pair_squash(trace, branch, target, save, owner)
        cancel = one(
            rf"PRF save-cancel tid=0 sn={save} owner={owner} phys={phys} "
            rf"gen={gen} boundary={branch[1]}\b"
        )
        ordered(wait, branch, undo, cancel)

    if mode == "before":
        discard = one(rf"PRF save-discard tid=0 sn={save} sq=\d+ captured=0\b")
        ordered(cancel, discard)
        require(
            not re.search(
                rf"PRF save-(?:capture|resident|retain|send|free) tid=0 "
                rf"sn={save}\b|PRF borrow-release tid=0 save={save}\b|{issue}",
                text,
            ),
            "Uncaptured SAVE transferred or released the borrower",
        )
        release = one(rf"PRF release tid=0 sn=\d+ arch=8 phys={phys}\b")
        ordered(discard, release)
        require(
            not re.search(
                rf"(Enqueue|Dequeue) integer P{phys}\b",
                text[hold.end() : release.end()],
            ),
            "Released a physical register still owned by the caller",
        )
        restored = phys
        first = trace.retired("restore")[1]
        require(trace.rob_prefixes == [save], "Unexpected LOAD after discard")
    else:
        capture = one(
            rf"PRF save-capture tid=0 sn={save} sq=(\d+) data={value}\b"
        )
        resident = one(
            rf"PRF save-resident tid=0 sn={save} owner={owner} arch=8 "
            rf"phys={phys} gen={gen} addr={slot}\b"
        )
        check_capture_permit(trace, "PRF", save, resident)
        grant = one(rf"PRF borrow-release tid=0 save={save} owner={owner} ")
        issued = one(issue)
        freed = one(rf"PRF save-free tid=0 sn={save} phys={phys} gen={gen}\b")
        returned = trace.find(rf"Enqueue integer P{phys}\b", hold.end())
        ordered(capture, resident, grant, issued, undo, freed, returned)
        trace.find(
            rf"regreturn tid=0 bank=int phys={phys} reason=squash\b",
            returned.end(),
            trace.retired("readback").start(),
        )
        if mode == "after":
            written = one(rf"{write}{link}\b")
            read = one(
                rf"{consume}\n[^\n]*RegFile: Access to int register {phys}, "
                rf"has data {link}\b"
            )
            ordered(issued, written, one(wake), read, branch)
            retain, _, _ = check_retained_write(
                trace, "PRF", save, slot, value, branch
            )
            require(retain[1] == capture[1], "Retained the wrong SQ entry")
        else:
            retired = one(rf"PRF save-retire tid=0 sn={save} owner={owner}\b")
            fault = one(rf"\[sn:{owner}\] Committing instruction with fault")
            ordered(retired, fault, undo)
            ordered(issued, fault)
        # A fault can redirect twice: a speculative LEAVE may be canceled
        # before the trap handler resumes execution. Only join by identity.
        retired_load = one(
            rf"PRF load-retire tid=0 sn=(\d+) owner=(\d+) arch=8 "
            rf"phys=(\d+) addr={slot}\b"
        )
        load, first, restored = retired_load.groups()
        alloc = one(
            rf"PRF load-inject tid=0 sn={load} owner={first} "
            rf"pc={pc('restore')} arch=8 new={restored} addr={slot}\b"
        )
        result = one(
            rf"PRF load-result tid=0 sn={load} phys={restored} "
            rf"addr={slot} value={value}\b"
        )
        ordered(undo, alloc, result, retired_load)
        for sn in trace.rob_prefixes:
            if sn not in (save, load):
                require(mode == "denied", "Unexpected recovery prefix")
                canceled = one(rf"PRF load-undo tid=0 sn={sn} arch=8 ")
                ordered(canceled, undo)

    # Verify both the old link mapping and A's restored s0 at actual reads.
    for label, sn, reg, bits in (
        ("readback", trace.retired("readback")[1], old, pc("link_value")),
        ("restore", first, restored, value),
    ):
        read = one(
            rf"Execute: Processing PC \({pc(label)}=>\S+, "
            rf"\[tid:0\] \[sn:{sn}\]\.\n"
            rf"[^\n]*RegFile: Access to int register {reg}, has data {bits}\b"
        )
        ordered(undo, read, trace.retired(label, sn), trace.retired("pass"))
    print(
        f"PASS {mode} SAVE={save} JAL={owner} P{phys} "
        f"consumer={user[1]} old=P{old} restored=P{restored}"
    )


if __name__ == "__main__":
    check(Path(sys.argv[1]))
