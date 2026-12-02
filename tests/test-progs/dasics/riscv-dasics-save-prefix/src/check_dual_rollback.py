# SPDX-License-Identifier: BSD-3-Clause
"""Verify rollback of an executed add and both of its recovery LOADs."""

import re

from prefix_trace import (
    check_squash_returns,
    ordered,
    require,
    rob_squash_window,
)


def check_dual_rollback(events, wrong, right):
    owner = wrong["owner"]
    loads = wrong["loads"]
    wrong_pc = events.pc("wrong_read")
    split = events.retired("branch")[1]
    branch = events.one(
        rf"\[tid:0\] Squashing due to branch mispred PC:{events.pc('branch')} "
        rf"\[sn:({split})\]"
    )
    sns = [load[1] for load in loads] + [owner]
    require(
        int(split) < int(sns[0]) < int(sns[1]) < int(owner),
        "The wrong-path LOADs and add must be younger than the branch",
    )
    inserted = [
        events.one(
            rf"\[tid:0\] \[sn:{sn}\] Inserting PC \({wrong_pc}=>\S+ into ROB\."
        )
        for sn in sns
    ]
    ordered(*inserted, branch)
    ordered(wrong["execute"], branch)
    start, stop = rob_squash_window(events, branch)
    for sn in reversed(sns):
        squashed = events.find(
            rf"\[tid:0\] Squashing instruction PC \({wrong_pc}=>\S+, "
            rf"seq num {sn}\.",
            start,
            stop,
        )
        start = squashed.end()
        require(
            not re.search(rf"PRF retire tid=0 sn={sn}\b", events.text),
            f"Wrong-path operation {sn} retired",
        )

    # Restrict the youngest-first undo sequence to this branch's Rename
    # request. A later squash cannot supply a missing history record.
    request = events.one(
        rf"(?m)^ *(\d+): (\S+): \[tid:0\] "
        rf"\[squash sn:{split}\] Squashing instructions\."
    )
    header = rf"(?m)^ *{request[1]}: {re.escape(request[2])}: "
    recovery = right["pops"][0]
    old_phys, dest = wrong["dest"].groups()[:2]
    undo = events.find(
        rf"{header}\[tid:0\] Removing history entry with sequence "
        rf"number {owner} "
        rf"\(archReg: 5 \(integer\), newPhysReg: {dest}, "
        rf"prevPhysReg: {old_phys}\)\.",
        request.end(),
        recovery.start(),
    )
    for load in reversed(loads):
        sn, _, arch, phys, addr, _ = load.groups()
        history = events.find(
            rf"{header}\[tid:0\] Removing history entry with sequence "
            rf"number {sn} "
            rf"\(archReg: {arch} \(integer\), newPhysReg: {phys}, "
            r"prevPhysReg: -1\)\.",
            undo.end(),
            recovery.start(),
        )
        undo = events.find(
            rf"{header}PRF load-undo tid=0 sn={sn} arch={arch} "
            rf"phys={phys} addr={addr}\b",
            history.end(),
            recovery.start(),
        )
    ordered(branch, request, undo, recovery, right["execute"])
    check_squash_returns(events, undo, recovery, wrong["pops"])
    require(
        right["dest"][1] == old_phys,
        "The refetched path received the wrong previous t0 mapping",
    )
    print(
        f"Branch {split} squashed LOADs {sns[0]}, {sns[1]} and add {owner}. "
        f"Returned P{loads[0][4]}, P{loads[1][4]} and P{dest} once. "
        f"Correct-path add {right['owner']} read both original slots."
    )
