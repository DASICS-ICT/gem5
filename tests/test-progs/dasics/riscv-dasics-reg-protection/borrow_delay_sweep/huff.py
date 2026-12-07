# SPDX-License-Identifier: BSD-3-Clause
"""Time replay of genuine libbzip2 Huffman calls with captured full-program inputs."""

import argparse
import csv
import json
import os
import re
import struct
import subprocess
from bisect import bisect_right
from pathlib import Path

from elftools.elf.elffile import ELFFile
from function_trace import (
    POLICIES,
    exit_tick,
    loan_events,
    read_json,
    verify_core,
)

BATCH = Path(__file__).resolve().parent
ELF = BATCH / "huffman/build/hw.elf"
SIM = BATCH / "delay-source/build/RISCV_DASICS/gem5.opt"


def records(dataset):
    data = (BATCH / "huff-input" / dataset / "huffman.calls").read_bytes()
    offset = 0
    result = []
    while offset < len(data):
        n, limit = struct.unpack_from("<ii", data, offset)
        assert 0 < n <= 258 and limit > 0
        end = offset + 8 + n * 5
        assert end <= len(data)
        inputs = struct.unpack_from(f"<{n}i", data, offset + 8)
        sizes = data[offset + 8 + 4 * n : end]
        assert min(inputs) >= 0 and all(0 < l <= limit for l in sizes)
        result.append((n, limit, sum(inputs)))
        offset = end
    assert 0 < len(result) <= 256 and offset == len(data)
    return result


def run(dataset, policy, verify_only=False):
    n = len(records(dataset))
    case = BATCH / dataset / policy
    work = case / "work"
    out = case / "m5out"
    freq = BATCH / "huff-input" / dataset / "huffman.calls"
    elf = ELF.with_name("sw.elf") if policy == "sw" else ELF
    real_policy = "off" if policy == "sw" else policy
    with elf.open("rb") as f:
        table = ELFFile(f).get_section_by_name(".symtab")

        def symbol(k):
            return table.get_symbol_by_name(k)[0]

        labels = (
            "huff_gate",
            "gate_call",
            "b_huff",
            "gate_return",
            "gate_ret",
            "b_huff_fail",
        )
        pcs = {k: symbol(k)["st_value"] for k in labels}
        lo = pcs["b_huff"]
        hi = lo + symbol("b_huff")["st_size"]
        assert symbol("__dasics_context_size")["st_value"] == 512
        assert (
            symbol("__dasics_untrusted_start")["st_value"] == lo
            and hi <= symbol("__dasics_untrusted_end")["st_value"]
        )
    if not verify_only:
        work.mkdir(parents=True, exist_ok=False)
        cmd = [
            str(SIM),
            "--listener-mode=off",
            f"--outdir={out}",
            "--debug-flags=PcCountTracker",
            "--debug-file=retire.log",
            str(BATCH / "config.py"),
            "--workdir",
            str(work),
            "--stdout",
            str(work / "stdout"),
            "--stderr",
            str(work / "stderr"),
        ]
        for k, v in pcs.items():
            cmd.extend(("--retired-pc", f"{k}={v:#x}"))
        cmd.extend([str(elf), str(freq)])
        (case / "command.json").write_text(json.dumps(cmd, indent=2) + "\n")
        with (case / "gem5.log").open("w") as log:
            subprocess.run(
                cmd,
                cwd=work,
                env=os.environ
                | dict(
                    MAINSORT_BORROW_POLICY=real_policy,
                    DASICS_BORROW_WAIT_LOG=str(case / "wait.csv"),
                ),
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=3600,
            )
    assert (
        work / "stdout"
    ).read_text().strip() == f"validated {n} real BZ2_hbMakeCodeLengths calls"
    end = exit_tick(case / "gem5.log")
    verify_core(out, elf, policy)
    counts = read_json(out / "retired-pcs.json")
    for k in labels:
        assert counts[k] == (0 if k == "b_huff_fail" else n)
    pc_ticks = []
    with (out / "retire.log").open() as f:
        for line in f:
            m = re.match(r"^(\d+): .*?retired pc=(0x[0-9a-fA-F]+)\b", line)
            if m:
                pc_ticks.append((int(m[1]), int(m[2], 16)))
    assert [pc for t, pc in pc_ticks] == [pcs[k] for k in labels[:-1]] * n
    intervals = [
        (pc_ticks[i][0], pc_ticks[i + 4][0]) for i in range(0, 5 * n, 5)
    ]

    def cycles(start, end):
        q, r = divmod(end - start, 500)
        assert r == 0 and q >= 0
        return q

    with (case / "windows.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["occurrence", "start_tick", "end_tick", "cycles"])
        for i, (a, b) in enumerate(intervals, 1):
            writer.writerow((i, a, b, cycles(a, b)))
    prefix, borrowers = loan_events(out, policy, end)
    affected = set()
    body_borrowers = 0
    starts = [a for a, b in intervals]
    for r in borrowers:
        if lo <= int(r["pc"], 16) < hi:
            i = bisect_right(starts, int(r["tick"])) - 1
            assert 0 <= i < n and int(r["tick"]) <= intervals[i][1]
            body_borrowers += 1
            affected.add(i)
    whole = int(
        re.search(
            r"^system.cpu.numCycles\s+(\d+)",
            (out / "stats.txt").read_text(),
            re.M,
        )[1]
    )
    guest = int(
        re.search(r"^simInsts\s+(\d+)", (out / "stats.txt").read_text(), re.M)[
            1
        ]
    )
    result = dict(
        workload=dataset,
        policy=policy,
        status="PASS",
        calls=n,
        gate_sum_cycles=sum(cycles(a, b) for a, b in intervals),
        gate_to_exit_cycles=cycles(starts[0], end),
        whole_cycles=whole,
        **prefix,
        body_borrowers=body_borrowers,
        body_borrowing_calls=len(affected),
        guest_instructions=guest,
        start_tick=starts[0],
        exit_tick=end,
        first_gate_to_last_gate_ret_cycles=cycles(starts[0], intervals[-1][1]),
        oracle="QEMU on official test, frequencies -> exact code lengths; output sentinel checked",
    )
    (case / "result.tmp").write_text(json.dumps(result, indent=2) + "\n")
    (case / "result.tmp").replace(case / "result.json")
    print(dataset, policy, n, result["gate_to_exit_cycles"], body_borrowers)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=("huff-program", "huff-dryer"))
    parser.add_argument("policy", choices=("capture", *POLICIES))
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    dataset, policy = args.dataset, args.policy
    if policy == "capture":
        r = records(dataset)
        print(
            json.dumps(
                dict(
                    dataset=dataset,
                    calls=len(r),
                    validated_record_shape=True,
                    official_stdout_matched=True,
                    min_alpha=min(k[0] for k in r),
                    max_alpha=max(k[0] for k in r),
                ),
                indent=2,
            )
        )
    else:
        run(dataset, policy, args.verify_only)
