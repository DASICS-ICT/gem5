# SPDX-License-Identifier: BSD-3-Clause
"""Check the v5_full store/load replay against the guest's ELF symbols."""

import argparse
import gzip
import re
import subprocess
import sys
from pathlib import Path


def check_replay(trace, symbols, *, fetch_stride=None):
    load = rf"\({symbols['order_load']:#x}=>[^\s]*"
    store = rf"\({symbols['order_store']:#x}=>[^\s]*"
    sn = r"\[sn:(\d+)\]"
    created = rf"Instruction PC {load} created {sn}"
    fetched = list(
        map(int, re.findall(rf"Instruction PC \S+ created {sn}", trace))
    )
    if not fetched:
        raise ValueError("Missing Fetch sequence numbers")
    if fetch_stride is None:
        # Offline replay also accepts complete traces from the one-slot model.
        fetch_stride = fetched[0]
    if fetch_stride not in (2, 3) or any(
        seq != fetch_stride * i for i, seq in enumerate(fetched, 1)
    ):
        raise ValueError(
            f"Expected Fetch sequence numbers at stride {fetch_stride}"
        )
    # This workload has no prefixes. Every instruction entering the ROB
    # must have been created by Fetch, including at the replay boundary.
    inserted = set(
        map(int, re.findall(rf"{sn} Inserting PC \S+ into ROB\.", trace))
    )
    if not inserted or inserted.difference(fetched):
        raise ValueError(
            "Unexpected ROB insertion in a reserved sequence slot"
        )
    pos = 0

    def expect(pattern):
        nonlocal pos
        match = re.compile(pattern).search(trace, pos)
        if match is None:
            raise ValueError(f"Missing replay event matching {pattern}")
        pos = match.end()
        return match

    old = int(expect(created)[1])
    # The inclusive squash boundary is one less than the violating load.
    cutoff = old - 1

    pair = expect(
        rf"LDSTQ detected a violation\. Violator PC: {load} \[sn:{old}\], "
        rf"inst PC: {store} {sn}"
    )
    expect(
        rf"Memory violation, squashing violator and younger insts, "
        rf"PC: {load} \[sn:{old}\]"
    )
    expect(rf"Squashing due to order violation \[sn:{old}\]")
    expect(rf"Redirecting to PC {load}")
    expect(rf"Squashing instructions until \[sn:{cutoff}\]")
    expect(rf"Squashing instruction PC {load}, seq num {old}\.")
    new = int(expect(created)[1])
    if not {old, new} <= inserted:
        raise ValueError(
            "Missing ROB insertion of the original or refetched load"
        )
    committed = rf"{sn} Committing instruction with PC {load}"
    if not int(pair[1]) < old < new:
        raise ValueError(
            "Unexpected order of store, original load and refetch"
        )
    if re.findall(committed, trace) != [str(new)]:
        raise ValueError(
            f"Expected only the refetched load SN {new} to commit"
        )
    expect(rf"\[sn:{new}\] Committing instruction with PC {load}")
    expect(rf"Committing instruction with PC \({symbols['pass']:#x}=>")
    print(
        f"Store PC={symbols['order_store']:#x} SN={pair[1]}, "
        f"load PC={symbols['order_load']:#x} SN={old} squashed, "
        f"reserved preceding SNs {old - fetch_stride + 1}..{cutoff} empty, "
        f"cutoff={cutoff}, refetched SN={new} committed, "
        "guest load matched the stored value."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nm")
    parser.add_argument("gem5")
    parser.add_argument("--outdir", type=Path, required=True)
    parser.add_argument("config")
    parser.add_argument("elf")
    args = parser.parse_args()
    trace = args.outdir / "mem-order.trace.gz"
    result = subprocess.run(
        [
            args.gem5,
            "--listener-mode=off",
            f"--outdir={args.outdir}",
            "--debug-flags=Fetch,IEW,Commit,ROB",
            f"--debug-file={trace.name}",
            args.config,
            args.elf,
        ]
    )
    if result.returncode:
        return (
            128 - result.returncode
            if result.returncode < 0
            else result.returncode
        )
    nm = subprocess.check_output(
        [args.nm, "--defined-only", args.elf], text=True
    )
    symbols = {
        name: int(addr, 16)
        for addr, _, name in (line.split() for line in nm.splitlines())
    }
    with gzip.open(trace, "rt") as stream:
        check_replay(stream.read(), symbols, fetch_stride=3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
