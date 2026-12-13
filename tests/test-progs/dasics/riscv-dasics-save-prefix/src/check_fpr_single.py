# SPDX-License-Identifier: BSD-3-Clause
"""Check a one-bit floating borrow using the surviving guest operations."""

import re

from fpr_trace import check_spills
from prefix_trace import (
    ordered,
    require,
)
from save_capture import check_save_data


def check_fpr_single(events):
    one, pc, retired = events.one, events.pc, events.retired
    arch = events.symbols["prefix_arch"]
    mask = events.symbols["prefix_mask_value"]
    slot = events.symbols["prefix_save_address"]
    caller = events.symbols["prefix_caller_value"]
    fcsr = events.symbols["prefix_fcsr_value"]
    require(
        0 <= arch < 32
        and mask == 1 << (32 + arch)
        and slot == events.symbols["context_frame"] + 256 + 8 * arch,
        "The mask and trusted slot must identify the same FPR",
    )
    expected_bits = 0x7FF8000000000100 + arch if arch % 2 else 1 << 63
    require(caller == expected_bits, "Unexpected negative-zero or NaN bits")
    require(
        fcsr & 31 and 1 <= fcsr >> 5 <= 4, "Expected nonzero frm and fflags"
    )

    def execute(name, sn, operands):
        return one(
            rf"Execute: Processing PC \({pc(name)}=>\S+, "
            rf"\[tid:0\] \[sn:{sn}\]\.\n{operands}"
        )

    int_read = r"[^\n]*RegFile: Access to int register \d+, has data "
    float_read = r"[^\n]*RegFile: Access to float register "
    int_write = r"[^\n]*RegFile: Setting int register \d+ to "
    moved = execute(
        "mask_write", retired("mask_write")[1], rf"{int_read}{mask:#x}\b"
    )
    csr_write = retired("write_fcsr")
    execute("write_fcsr", csr_write[1], rf"{int_read}{fcsr:#x}\b")
    init = retired("caller_init")
    protect = retired("protect")
    saved = check_spills(events, {("FPR", arch): (slot, caller)})["FPR", arch]
    require(saved.generation == int(protect[1]), "Wrong PROREG owner")
    held = saved.phys
    borrow = one(
        rf"FPR borrow tid=0 sn={saved.owner} pc=(0x[\da-f]+) "
        rf"arch={events.symbols['prefix_pressure_reg']} old=\d+ new={held} "
        rf"gen={saved.generation}\b"
    )
    if not events.require_capture:
        check_save_data(events, "FPR", saved.sn, held, borrow[1], slot, caller)
    borrower_write = one(
        rf"Execute: Processing PC \({borrow[1]}=>\S+, "
        rf"\[tid:0\] \[sn:{saved.owner}\]\.\n"
        rf"(?:{float_read}\d+ has data 0x3ff0000000000000\n){{2}}"
        rf"[^\n]*RegFile: Setting float register {held} "
        rf"to {pc('pressure_value')}\b"
    )
    issue = one(rf"FPR borrow-issue tid=0 owner={saved.owner} phys={held}\b")
    borrower = one(rf"PRF retire tid=0 sn={saved.owner} pc={borrow[1]}\b")
    ordered(issue, borrower_write, borrower)
    if events.require_capture:
        # This ready add runs while older divides block SAVE retirement.
        retirement = one(
            rf"FPR save-retire tid=0 sn={saved.sn} owner={saved.owner}\b"
        )
        ordered(borrower_write, retirement, borrower)
    execute(
        "caller_init",
        init[1],
        rf"{int_read}{caller:#x}\n[^\n]*RegFile: Setting float register "
        rf"{held} to {caller:#x}\b",
    )
    ordered(moved, protect, retired("entry_read"))
    ordered(csr_write, protect)
    execute("entry_read", retired("entry_read")[1], rf"{int_write}(?:0x0|0)\b")

    callee = retired("callee_write")
    b_reg = one(
        rf"FPR rename tid=0 sn={callee[1]} pc={pc('callee_write')} arch={arch} "
        rf"old={held} new=(\d+)\b"
    )[1]
    require(int(b_reg) != held, "B overwrote the caller's original mapping")
    execute(
        "check_callee",
        retired("check_callee")[1],
        rf"{float_read}{b_reg} has data {pc('callee_value')}\n"
        rf"{int_write}{pc('callee_value')}\b",
    )
    load = one(
        rf"FPR load-inject tid=0 sn=(\d+) owner=(\d+) pc={pc('first_read')} "
        rf"arch={arch} new=(\d+) addr={slot:#x}\b"
    )
    sn, owner, q = load.groups()
    require(int(sn) + 1 == int(owner), "Expected a single recovery prefix")
    require(events.text.count("FPR load-inject ") == 1, "Duplicate FPR LOAD")
    mapped = one(
        rf"FPR rename tid=0 sn={sn} pc={pc('first_read')} "
        rf"arch={arch} old=-1 new={q}\b"
    )
    begin = events.text.rfind(
        "Sending instructions to IEW.", 0, mapped.start()
    )
    require(begin >= 0, "Missing LOAD Rename iteration")
    require(
        re.findall(
            r"Dequeue float P(\d+)\b", events.text[begin : mapped.start()]
        )
        == [q],
        "Recovery did not receive its destination from the ordinary FP FIFO",
    )
    result = one(
        rf"FPR load-result tid=0 sn={sn} phys={q} addr={slot:#x} "
        rf"value={caller:#x}\b"
    )
    consumer = one(
        rf"FPR load-consumer tid=0 sn={owner} src=0 phys={q} ready=[01]\b"
    )
    recovered = execute(
        "first_read",
        owner,
        rf"{float_read}{q} has data {caller:#x}\n"
        rf"{int_write}{caller:#x}\b",
    )
    ordered(mapped, load, result, recovered, retired("first_read", owner))
    ordered(load, consumer, recovered)
    committed = one(
        rf"FPR load-retire tid=0 sn={sn} owner={owner} arch={arch} "
        rf"phys={q} addr={slot:#x}\b"
    )
    ordered(result, committed, retired("first_read", owner))
    for name, value in (
        ("verify_result", caller),
        ("verify_slot", caller),
        ("verify_fcsr", fcsr),
    ):
        execute(
            name,
            retired(name)[1],
            rf"{int_read}{value:#x}\n" rf"{int_read}{value:#x}\b",
        )
    ordered(
        retired("verify_result"),
        retired("check_slot"),
        retired("verify_slot"),
        retired("read_fcsr"),
        retired("verify_fcsr"),
        retired("pass"),
    )
    print(
        f"f{arch}, mask {mask:#018x}: FP P{held} saved {caller:#018x} at "
        f"{slot:#x}; LOAD {sn} recovered it to FP P{q} for guest {owner}. "
        f"fcsr={pc('fcsr_value')}."
    )
