# SPDX-License-Identifier: BSD-3-Clause
"""Match a configuration loan to VL/SEW consumers after any refetch."""

import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from alloc_vector.check import load_trace
from prefix_trace import (
    ordered,
    require,
)
from save_capture import (
    check_capture_permit,
    check_save_data,
)


def check(folder):
    trace = load_trace(folder, False)
    one, pc, retired = trace.one, trace.pc, trace.retired
    name, text = folder.name, trace.text
    asm = (folder / "guest.asm").read_text()
    args = {
        "vsetvl": "t2,a6,t2",
        "vsetvli": "t2,t2,e16,m1,tu,mu",
        "vsetivli": "t2,1,e16,m1,tu,mu",
    }[name]
    target = pc("borrower")
    require(
        re.search(
            rf"(?m)^ +{target[2:]}:\s+[0-9a-f]{{8}}\s+{name}\s+{args}$", asm
        ),
        f"Wrong configuration at {target}",
    )

    # Join by the actual destination writer, excluding a SAVE at the same PC.
    def result(label, arch, value, sn=None):
        addr = pc(label)
        if sn is None:
            sn = retired(label)[1]
        rename = one(
            rf"PRF rename tid=0 sn={sn} pc={addr} arch={arch} "
            r"old=(\d+) new=(\d+) "
        )
        execute = one(
            rf"Execute: Processing PC \({addr}=>\S+, \[tid:0\] \[sn:{sn}\]\."
        )
        write = one(
            rf"{re.escape(execute.group())}\n"
            r"(?:[^\n]*RegFile: Access to [^\n]*\n)*"
            rf"[^\n]*RegFile: Setting int register {rename[2]} to {value}\b"
        )
        ordered(rename, write, retired(label, sn))
        return sn, rename, execute

    miss = trace.find(
        rf"PRF reject tid=0 sn=(\d+) pc={target} need=1 free=0\b"
    )
    owner, mapping, executed = result("borrower", 7, "0x1", miss[1])
    last = retired("last_write")[1]
    prev = one(
        rf"PRF rename tid=0 sn={last} pc={pc('last_write')} "
        rf"arch=7 old=\d+ new={mapping[1]} free=0\b"
    )
    ordered(prev, miss, mapping)
    count, count_map, _ = result("count", 29, "0")
    element, _, _ = result("element", 31, "0x1234")
    ordered(
        retired("borrower", owner),
        retired("count", count),
        retired("element", element),
        retired("leave"),
        retired("pass"),
    )
    if name != "vsetivli":
        redirect = one(
            rf"Squashing due to branch mispred PC:{target} \[sn:{owner}\]"
        )
        value = 8 if name == "vsetvl" else 1
        source = trace.find(
            rf"RegFile: Access to int register {mapping[1]}, "
            rf"has data {value:#x}\b",
            executed.end(),
            redirect.start(),
        )
        ordered(executed, source, redirect, count_map)
    if os.environ.get("LOAN_BASELINE") == "1":
        # An old-configuration consumer can itself borrow before redirection.
        require(
            not re.search(rf"save-inject tid=0 sn=\d+ owner={owner}\b", text),
            "Baseline borrowed for the configuration",
        )
        if " save-inject " in text:
            spec = one(
                rf"PRF save-inject tid=0 sn=(\d+) owner=(\d+) "
                rf"pc={pc('count')} "
            )
            require(
                int(owner) < int(spec[2]) < int(count),
                "Wrong-path consumer confused with refetch",
            )
            cancel = one(
                rf"PRF save-cancel tid=0 sn={spec[1]} owner={spec[2]} "
                rf"phys=\d+ gen=\d+ boundary={owner}\b"
            )
            ordered(mapping, spec, cancel, count_map)
        print(
            f"PASS {name} baseline owner={owner} consumers={count}/{element}"
        )
        return

    require(text.count(" save-inject ") == 1, "Expected one SAVE")
    inject = one(
        rf"PRF save-inject tid=0 sn=(\d+) owner={owner} pc={target} "
        r"phys=(\d+) gen=(\d+) need=1 free=0\b"
    )
    save, phys, gen = inject.groups()
    require(phys == mapping[2] != mapping[1], "Bad configuration mapping")
    protect = one(rf"PRF protect tid=0 sn={gen} arch=8 phys={phys}\b")
    bind = one(
        rf"PRF borrow tid=0 sn={owner} pc={target} arch=7 "
        rf"old={mapping[1]} new={phys} gen={gen}\b"
    )
    addr = trace.symbols["prefix_save_address"]
    bits = trace.symbols["prefix_caller_value"]
    check_save_data(trace, "PRF", save, phys, target, addr, bits)
    resident = one(
        rf"PRF save-resident tid=0 sn={save} owner={owner} arch=8 "
        rf"phys={phys} gen={gen} addr={addr:#x}\b"
    )
    check_capture_permit(trace, "PRF", save, resident)
    permit = one(
        rf"PRF borrow-release tid=0 save={save} owner={owner} "
        r"operands_ready=([01])\b"
    )
    ready = one(
        r"Instruction is ready to issue, putting it onto the ready list, "
        rf"PC \S+ opclass:\d+ \[sn:{owner}\]"
    )
    issue = one(rf"PRF borrow-issue tid=0 owner={owner} phys={phys}\b")
    saved = one(rf"PRF save-retire tid=0 sn={save} owner={owner}\b")
    ordered(
        protect, miss, inject, bind, mapping, permit, ready, issue, executed
    )
    ordered(saved, retired("borrower", owner))
    # Both register forms read the preceding t2. VSETVLI deliberately
    # delays AVL; VSETVL's type source can also be pending at capture.
    if name == "vsetivli":
        require(permit[1] == "1", "Immediate configuration waited on a source")
    elif name == "vsetvli" or permit[1] == "0":
        require(permit[1] == "0", "AVL should be pending at SAVE capture")
        wb = one(rf"Sending instructions to commit, \[sn:{last}\]")
        wake = one(rf"Waking up a dependent instruction, \[sn:{owner}\]")
        ordered(permit, wb, wake, ready)
    load = one(
        rf"PRF load-inject tid=0 sn=(\d+) owner=(\d+) "
        rf"pc={pc('first_read')} arch=8 new=(\d+) addr={addr:#x}\b"
    )
    restored = one(
        rf"PRF load-result tid=0 sn={load[1]} phys={load[3]} "
        rf"addr={addr:#x} value={bits:#x}\b"
    )
    ordered(load, restored, retired("first_read", load[2]), retired("pass"))
    print(
        f"PASS {name} SAVE={save} owner={owner} P{mapping[1]}->P{phys} "
        f"operands_ready={permit[1]} consumers={count}/{element} "
        f"VL=1 SEW=16 LOAD={load[1]}"
    )


if __name__ == "__main__":
    check(Path(sys.argv[1]))
