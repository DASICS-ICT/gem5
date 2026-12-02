# SPDX-License-Identifier: BSD-3-Clause
"""Check a precise exception on the second of two recovery loads."""

from check_dual_replay import check_partial_recovery
from prefix_trace import (
    ordered,
    require,
)


def check_fault_recovery(events):
    first, second, retry = check_partial_recovery(events)
    pc = events.pc("dual_read")
    first_commit = events.one(
        rf"PRF load-retire tid=0 sn={first[1]} owner={first[2]} "
        rf"arch=8 phys={first[4]} addr={first[5]}\b"
    )
    fault = events.one(rf"Fault \(Address, 5\) at PC: \({pc}=>")
    delivery = events.one(
        rf"\[tid:0\] \[sn:{second[1]}\] Committing instruction with fault"
    )
    undo = events.one(
        rf"PRF load-undo tid=0 sn={second[1]} arch=9 "
        rf"phys={second[4]} addr={second[5]}\b"
    )
    require(
        f"PRF load-result tid=0 sn={second[1]} " not in events.text,
        "The denied recovery load wrote back a result",
    )
    ordered(first_commit, fault, delivery, undo, retry)
    ordered(
        delivery,
        events.retired("fault_return"),
        events.retired("dual_read", retry[2]),
        events.retired("pass"),
    )
    print(
        f"LOAD {first[1]} committed s0 before LOAD {second[1]} took a "
        f"load-access fault. The handler checked mepc={pc}, mtval={second[5]}; "
        f"retry LOAD {retry[1]} recovered only s1 for add {retry[2]}."
    )
