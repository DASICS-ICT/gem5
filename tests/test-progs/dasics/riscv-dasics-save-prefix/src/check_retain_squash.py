# SPDX-License-Identifier: BSD-3-Clause
"""Verify authorized SAVE data survives its speculative owner's squash."""

import re

from check_prefix import (
    check_pair_squash,
    check_readback,
    store_data,
)
from prefix_trace import (
    ordered,
    require,
)
from save_capture import SaveExecutions


def check_retained_write(events, bank, save, slot, bits, branch):
    """Join retention, one accepted write, and completion by SAVE and SQ."""
    retain = events.one(
        rf"{bank} save-retain tid=0 sn={save} sq=(\d+) translated=([01])\b"
    )
    sent = events.one(
        rf"{bank} save-send tid=0 sn={save} sq={retain[1]} "
        rf"addr={slot} data={bits} retained=1\b"
    )
    complete = events.one(
        rf"{bank} save-complete tid=0 sn={save} sq={retain[1]} retained=1\b"
    )
    for operation in ("send", "complete"):
        require(
            len(
                re.findall(
                    rf"{bank} save-{operation} tid=0 sn={save}\b", events.text
                )
            )
            == 1,
            f"Retained SAVE {save} has multiple {operation} events",
        )
    ordered(branch, retain, sent, complete)
    return retain, sent, complete


def check_retain_squash(events):
    text, symbols = events.text, events.symbols
    one, pc, retired = events.one, events.pc, events.retired
    slot, caller = pc("save_address"), pc("caller_value")
    require(
        symbols["prefix_arch"] == 8
        and symbols["prefix_caller_value"] == 0x401
        and symbols["prefix_callee_value"] == 0x101,
        "Expected the directed s0 caller/callee values",
    )
    inject = one(
        r"PRF save-inject tid=0 sn=(\d+) owner=(\d+) pc=(0x[\da-f]+) "
        r"phys=(\d+) gen=(\d+) need=1 free=0\b"
    )
    save, owner, owner_pc, held, generation = inject.groups()
    require(
        symbols["prefix_writes"]
        <= int(owner_pc, 0)
        < symbols["prefix_writes_end"]
        and events.rob_prefixes == [save],
        "Expected only the wrong-path pressure writer's SAVE",
    )
    require(
        not re.search(r"(?:PRF|FPR) load-inject |FPR save-inject ", text),
        "Unexpected additional prefix",
    )
    protect = one(rf"PRF protect tid=0 sn={generation} arch=8 phys={held}\b")
    require(retired("protect")[1] == generation, "Wrong generation")
    b_sn = retired("callee_write")[1]
    b_map = one(
        rf"PRF rename tid=0 sn={b_sn} pc={pc('callee_write')} arch=8 "
        rf"old={held} new=(\d+)\b"
    )[1]
    hold = one(rf"PRF hold tid=0 sn={b_sn} arch=8 phys={held}\b")
    borrow = one(
        rf"PRF borrow tid=0 sn={owner} pc={owner_pc} arch=7 "
        rf"old=(\d+) new={held} gen={generation}\b"
    )
    wait = one(rf"PRF borrow-wait tid=0 owner={owner} operands_ready=1\b")
    branch = one(
        rf"\[tid:0\] Squashing due to branch mispred PC:{pc('branch')} "
        r"\[sn:(\d+)\]"
    )
    require(branch[1] == retired("branch")[1], "Wrong branch instance")
    ordered(protect, hold, inject, borrow, wait, branch)
    check_pair_squash(events, branch, owner_pc, save, owner)
    undo = one(
        rf"PRF borrow-undo tid=0 sn={owner} arch=7 phys={held} "
        rf"restored={borrow[1]} gen={generation}\b"
    )
    cancel = one(
        rf"PRF save-cancel tid=0 sn={save} owner={owner} phys={held} "
        rf"gen={generation} boundary={branch[1]}\b"
    )
    ordered(branch, undo, cancel)
    require(
        not re.search(
            rf"Issuing instruction PC \S+ \[sn:{owner}\]|"
            rf"PRF borrow-issue tid=0 owner={owner}\b|"
            rf"PRF (?:save-retire|save-resident) tid=0 sn={save}\b|"
            rf"PRF borrow-release tid=0 save={save}\b",
            text,
        ),
        "Squashed SAVE retired or granted its borrower an issue permit",
    )
    parsed = SaveExecutions()
    for line in text.splitlines():
        parsed.observe(line, {int(save)})
    retain, sent, complete = check_retained_write(
        events, "PRF", save, slot, caller, branch
    )
    require(retain[2] == "0", "Squash missed the pending translation")
    capture = one(
        rf"PRF save-capture tid=0 sn={save} sq={retain[1]} "
        rf"data={caller}\b"
    )
    require(
        len(parsed.attempts[int(save)]) == 1,
        "Retained SAVE re-executed instead of using its captured data",
    )
    parsed.check(int(save), "PRF", int(held), int(owner_pc, 0), None)
    ready = one(rf"PRF save-retain-ready tid=0 sn={save} sq={retain[1]}\b")
    translation = one(
        rf"save-retain-translation tid=0 sn={save} " rf"va={slot} fault=none\b"
    )
    sq = one(rf"PRF save-sq tid=0 sn={save} va={slot} data={caller}\b")
    ordered(
        inject, capture, branch, retain, translation, ready, sq, sent, complete
    )
    expected_slot = caller

    store_sns = []
    for label in ("before", "after"):
        store_pc = pc(f"wrong_{label}")
        sn = one(
            rf"\[tid:0\] \[sn:(\d+)\] Inserting PC "
            rf"\({store_pc}=>\S+ into ROB\."
        )[1]
        store_sns.append(int(sn))
        written = store_data(
            events,
            store_pc,
            sn,
            r"\d+",
            pc("wrong_value"),
            pc(f"{label}_address"),
        )
        ordered(written, branch)
        squashed = one(
            rf"Store Instruction PC \({store_pc}=>\S+ squashed, "
            rf"idx:\d+ \[sn:{sn}\]"
        )
        ordered(branch, squashed)
        require(
            not re.search(rf"PRF retire tid=0 sn={sn}\b", text)
            and not re.search(
                rf"D-Cache: Writing back store [^\n]*\[sn:{sn}\]", text
            ),
            f"Wrong-path ordinary store {sn} retired or wrote memory",
        )
    require(
        store_sns[0] < int(save) < int(owner) < store_sns[1],
        "Ordinary stores did not surround the retained SAVE",
    )

    leave = retired("leave")
    release = one(
        rf"PRF release tid=0 sn={leave[1]} arch=8 phys={held}\n"
        rf"[^\n]*Enqueue integer P{b_map}\b"
    )
    first = retired("first_read")
    require(
        not re.search(
            rf"(?:Enqueue|Dequeue) integer P{held}\b|"
            rf"RegFile: Setting int register {held} to ",
            text[hold.end() : first.start()],
        ),
        f"A's protected P{held} was freed or overwritten before its read",
    )
    ordered(cancel, release, first)
    for label, phys, value in (
        ("verify_callee", b_map, pc("callee_value")),
        ("first_read", held, caller),
    ):
        sn = retired(label)[1]
        one(
            rf"Execute: Processing PC \({pc(label)}=>\S+, "
            rf"\[tid:0\] \[sn:{sn}\]\.\n"
            rf"[^\n]*RegFile: Access to int register {phys}, has data {value}\n"
            rf"[^\n]*RegFile: Access to int register \d+, has data {value}\b"
        )
    for label, value in (
        ("slot", expected_slot),
        ("before", pc("before_sentinel")),
        ("after", pc("after_sentinel")),
    ):
        address = slot if label == "slot" else pc(f"{label}_address")
        pattern = r"(?:0x)?0" if int(value, 0) == 0 else value
        check_readback(events, label, address, pattern)
    for label in ("before", "after"):
        writers = re.findall(
            rf"D-Cache: Writing back store idx:\d+ PC:\S+ "
            rf"to Addr:{pc(f'{label}_address')}, data:\S+ \[sn:(\d+)\]",
            text,
        )
        require(
            writers == [retired(f"init_{label}")[1]],
            f"Squashed ordinary stores modified the {label} target: {writers}",
        )
    writers = re.findall(
        rf"D-Cache: Writing back store idx:\d+ PC:\S+ to Addr:{slot}, "
        r"data:\S+ \[sn:(\d+)\]",
        text,
    )
    require(
        writers == [save],
        f"Unexpected trusted-slot writes: {writers}",
    )
    ordered(
        first,
        retired("verify_slot"),
        retired("verify_before"),
        retired("verify_after"),
        retired("pass"),
    )
    print(
        f"SAVE {save} retained "
        f"across branch {branch[1]}; owner {owner} never issued. "
        f"A read {caller} from P{held}; frame={expected_slot}. "
        "Both ordinary-store targets retained their sentinels."
    )
