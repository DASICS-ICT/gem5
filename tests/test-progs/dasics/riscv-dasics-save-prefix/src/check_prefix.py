# SPDX-License-Identifier: BSD-3-Clause
"""Check a speculative SAVE and its borrower in a single-hart O3 trace."""

import argparse
import gzip
import re
import subprocess
import sys
from pathlib import Path


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_trace(trace, symbols):
    def find(pattern, start=0, end=None):
        stop = len(trace) if end is None else end
        match = re.compile(pattern, re.MULTILINE).search(trace, start, stop)
        require(match, f"Missing event matching {pattern}")
        return match

    # PC identifies the guest's static write window. All subsequent joins use
    # the dynamic identity so repeated fetches cannot supply missing events.
    candidates = []
    for match in re.finditer(
        r"^ *(\d+): .*?: PRF save-inject tid=0 sn=(\d+) owner=(\d+) "
        r"pc=(0x[\da-f]+) phys=(\d+) gen=(\d+) need=(\d+) free=(\d+)$",
        trace,
        re.MULTILINE,
    ):
        pc = int(match[4], 16)
        if symbols["prefix_writes"] <= pc < symbols["prefix_writes_end"]:
            candidates.append(match)
    require(
        len(candidates) == 1,
        f"Expected one SAVE in the write window, saw {len(candidates)}",
    )
    inject = candidates[0]
    tick, save, owner = map(int, inject.group(1, 2, 3))
    pc, phys, gen = inject.group(4, 5, 6)
    require(owner % 2 == 0 and save == owner - 1, "Wrong SAVE sequence")
    require(int(inject[7]) > int(inject[8]), "No integer register shortage")
    require(
        len(
            re.findall(rf"PRF save-inject tid=0 sn=\d+ owner={owner}\b", trace)
        )
        == 1,
        f"Duplicate SAVE for owner {owner}",
    )

    head = (
        r"^ *(\d+): .*?: \[tid:0\] Processing instruction "
        rf"\[sn:{owner}\] with PC \({pc}=>"
    )
    find(head, end=inject.start())
    borrow = find(
        rf"PRF borrow tid=0 sn={owner} pc={pc} arch=(\d+) old=(\d+) "
        rf"new={phys} gen={gen}\b",
        inject.end(),
    )
    retries = re.compile(head, re.MULTILINE).finditer(
        trace, inject.end(), borrow.start()
    )
    retry = next((entry for entry in retries if int(entry[1]) > tick), None)
    require(retry, "Owner was never retried in a later cycle")
    arch, old = borrow.groups()
    require(old != phys, "Borrow did not change the destination mapping")
    renamed = find(
        rf"PRF rename tid=0 sn={owner} pc={pc} arch={arch} old={old} "
        rf"new={phys}\b",
        borrow.end(),
    )

    protect = find(rf"PRF protect tid=0 sn={gen} arch=8 phys={phys}\b")
    hold = find(
        rf"PRF hold tid=0 sn=\d+ arch=8 phys={phys}\b",
        protect.end(),
        inject.start(),
    )
    pc_state = rf"\({pc}=>\S+"

    def rob_insert(sn):
        return rf"\[tid:0\] \[sn:{sn}\] Inserting PC {pc_state} into ROB\."

    save_rob = find(rob_insert(save), inject.end())
    owner_rob = find(rob_insert(owner), max(save_rob.end(), renamed.end()))
    iq = find(
        rf"Adding instruction \[sn:{owner}\] PC {pc_state} to the IQ\.",
        renamed.end(),
    )
    ready = find(
        rf"PRF borrow-wait tid=0 owner={owner} operands_ready=1\b",
        renamed.end(),
    )
    find(r"Thread 0: Issuing instruction PC ")
    issued = rf"Thread 0: Issuing instruction PC \S+ \[sn:{owner}\]"
    require(not re.search(issued, trace), f"Borrower {owner} issued")

    branch = find(
        r"\[tid:0\] Squashing due to branch mispred "
        rf"PC:{symbols['prefix_branch']:#x} \[sn:(\d+)\]",
        max(owner_rob.end(), iq.end(), ready.end()),
    )
    boundary = int(branch[1])
    require(boundary < save, "SAVE is older than the mispredicted branch")
    find(
        rf"PRF save-sq tid=0 sn={save} va={symbols['prefix_save_address']:#x} "
        rf"data={symbols['prefix_caller_value']:#x}\b",
        inject.end(),
        branch.start(),
    )
    start = find(r"Starting to squash within the ROB\.", branch.end())
    # doSquash can clear a single request in several cycles. Bound the
    # search before the next call to ROB::squash starts another request.
    next_request = trace.find(
        "Starting to squash within the ROB.", start.end()
    )
    stop = len(trace) if next_request == -1 else next_request
    cutoff = find(
        rf"\[tid:0\] Squashing instructions until \[sn:{boundary}\]",
        start.end(),
        stop,
    )
    squash = rf"\[tid:0\] Squashing instruction PC {pc_state}, seq num "
    owner_squash = find(rf"{squash}{owner}\.", cutoff.end(), stop)
    find(rf"{squash}{save}\.", owner_squash.end(), stop)
    normal_retire = rf"PRF retire tid=0 sn=(?:{save}|{owner})\b"
    require(not re.search(normal_retire, trace), "Wrong-path pair retired")

    undo = find(
        rf"PRF borrow-undo tid=0 sn={owner} arch={arch} phys={phys} "
        rf"restored={old} gen={gen}\b",
        branch.end(),
    )
    cancel = find(
        rf"PRF save-cancel tid=0 sn={save} owner={owner} phys={phys} "
        rf"gen={gen} boundary={boundary}\b",
        undo.end(),
    )
    release = find(
        rf"PRF release tid=0 sn=\d+ arch=8 phys={phys}\b",
        max(cancel.end(), owner_squash.end()),
    )
    # The most recent FIFO operation establishes P was allocated at the hold.
    fifo = re.compile(rf"(Enqueue|Dequeue) integer P{phys}\b")
    before_hold = list(fifo.finditer(trace, 0, hold.start()))
    require(
        before_hold and before_hold[-1][1] == "Dequeue",
        f"P{phys} was not allocated when the s0 overwrite retired",
    )
    require(
        not fifo.search(trace, hold.end(), release.start()),
        f"Held P{phys} crossed the integer free list",
    )
    find(
        rf"PRF retire tid=0 sn=\d+ pc={symbols['prefix_pass']:#x}\b",
        owner_squash.end(),
    )
    print(
        f"tid=0 branch={boundary} SAVE={save} owner={owner} pc={pc} "
        f"borrowed s0/P{phys} for x{arch}, retried at {retry[1]} after "
        f"injection at {tick}. Both squashed. Guest checks passed."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nm")
    parser.add_argument("gem5", nargs="?")
    parser.add_argument("config", nargs="?")
    parser.add_argument("elf")
    parser.add_argument("--outdir", type=Path)
    parser.add_argument("--trace", type=Path, help="check an existing trace")
    args = parser.parse_intermixed_args()
    trace = args.trace
    if trace is None:
        if not (args.gem5 and args.config and args.outdir):
            parser.error(
                "running the probe requires gem5, config and --outdir"
            )
        trace = args.outdir / "save-prefix.trace.gz"
        result = subprocess.run(
            [
                args.gem5,
                "--listener-mode=off",
                f"--outdir={args.outdir}",
                "--debug-flags=O3RegPressure,Rename,Commit,ROB,IQ,FreeList",
                f"--debug-file={trace.name}",
                args.config,
                args.elf,
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        print(result.stdout, end="")
        if result.returncode:
            return (
                result.returncode
                if result.returncode > 0
                else 128 - result.returncode
            )
        require(
            "because semi:ADP_Stopped_ApplicationExit." in result.stdout,
            "Guest did not reach its semihosting exit",
        )

    output = subprocess.check_output(
        [args.nm, "--defined-only", args.elf], text=True
    )
    symbols = {
        name: int(address, 16)
        for address, _, name in (row.split() for row in output.splitlines())
        if name.startswith("prefix_")
    }
    opener = gzip.open if trace.suffix == ".gz" else open
    with opener(trace, "rt") as stream:
        check_trace(stream.read(), symbols)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ValueError as error:
        sys.exit(str(error))
