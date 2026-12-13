# SPDX-License-Identifier: BSD-3-Clause
"""Evidence shared by the single-FPR, FMA and mixed-bank regressions."""

import re
from typing import NamedTuple

from prefix_trace import (
    ordered,
    require,
)
from save_capture import (
    SaveExecutions,
    save_permit_gate,
)


class Saved(NamedTuple):
    sn: int
    owner: int
    arch: int
    phys: int
    generation: int


def check_spills(events, slots):
    """Match the tagged SAVE/SQ/borrow/LEAVE chain for each (bank, arch)."""
    one = events.one
    leave = events.retired("leave")
    lo, hi = (
        events.symbols[f"prefix_pressure_{edge}"] for edge in ("begin", "end")
    )
    require(
        events.symbols["untrusted_start"]
        <= lo
        < hi
        <= events.symbols["untrusted_end"],
        "Borrower pressure window outside B",
    )
    saved = {}
    previous_borrower = None
    requests = list(
        re.finditer(
            r"(PRF|FPR) save-inject tid=0 sn=(\d+) owner=(\d+) pc=(0x[\da-f]+) "
            r"phys=(\d+) gen=(\d+) need=1 free=0\b",
            events.text,
        )
    )
    require(len(requests) == len(slots), "Wrong number of saves")
    # A translated retry can publish long after a different SAVE captured.
    # Parse the whole window once so each read and reuse stays with its SN.
    attempts = SaveExecutions()
    if events.require_capture:
        sns = {int(req[2]) for req in requests}
        for line in events.text.splitlines():
            attempts.observe(line, sns)
    for req in requests:
        bank, sn, owner, pc, phys, gen = req.groups()
        require(
            int(sn) == int(owner) - 1
            and int(owner) % events.fetch_stride == 0
            and lo <= int(pc, 16) < hi,
            "Wrong SAVE/owner or B PC",
        )
        resident = one(
            rf"{bank} save-resident tid=0 sn={sn} owner={owner} "
            rf"arch=(\d+) phys={phys} gen={gen} addr=(0x[\da-f]+)\b"
        )
        key = bank, int(resident[1])
        require(
            key in slots and key not in saved,
            f"Unexpected saved register {key}",
        )
        slot, value = slots[key]
        require(int(resident[2], 16) == slot, f"Wrong slot for {key}")
        arch = key[1]
        protect = one(
            rf"{bank} protect tid=0 sn={gen} arch={arch} phys={phys}\b"
        )
        hold = one(rf"{bank} hold tid=0 sn=\d+ arch={arch} phys={phys}\b")
        sq = one(
            rf"{bank} save-sq tid=0 sn={sn} va={slot:#x} data={value:#x}\b"
        )
        retirement = one(rf"{bank} save-retire tid=0 sn={sn} owner={owner}\b")
        permit = one(rf"{bank} borrow-release tid=0 save={sn} owner={owner}\b")
        issue = one(rf"{bank} borrow-issue tid=0 owner={owner} phys={phys}\b")
        borrower = one(rf"PRF retire tid=0 sn={owner} pc={pc}\b")
        handoff = one(
            rf"{bank} leave-slot tid=0 sn={leave[1]} arch={arch} "
            rf"old=(\d+) addr={slot:#x}\b"
        )
        commit = one(
            rf"{bank} slot-commit tid=0 sn={leave[1]} arch={arch} addr={slot:#x}\b"
        )
        fifo = "float" if bank == "FPR" else "integer"
        freed = one(
            rf"{bank} leave-slot-retire tid=0 sn={leave[1]} arch={arch} old={handoff[1]}\n"
            rf"[^\n]*Enqueue {fifo} P{handoff[1]}\b"
        )
        gate = save_permit_gate(events, bank, sn, arch, retirement, resident)
        if events.require_capture:
            attempts.check(
                int(sn),
                bank,
                int(phys),
                int(pc, 0),
                (slot, value),
                expected_pa=slot,
            )
        ordered(protect, hold, req, sq, retirement, borrower)
        ordered(resident, handoff, commit, leave, freed)
        ordered(gate, permit, issue, borrower, leave)
        if previous_borrower:
            ordered(previous_borrower, borrower)
        previous_borrower = borrower
        saved[key] = Saved(int(sn), int(owner), arch, int(phys), int(gen))
    return saved
