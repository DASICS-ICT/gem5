# SPDX-License-Identifier: BSD-3-Clause
"""Check FIFO ownership in the faulting guest and every AUTO decision."""

import argparse
import configparser
import gzip
import re
import subprocess
from collections import (
    Counter,
    defaultdict,
)
from pathlib import Path

ROW = re.compile(r"\s*(\d+): \S+: (PRF|FPR) ([\w-]+) (.+)")
FIELD = re.compile(r"(\w+)=(0x[\da-fA-F]+|\d+)")


def verify_auto(out):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(out / "config.ini")
    period = int(cfg[cfg["system.cpu"]["clk_domain"]]["clock"])
    scores = {"PRF": 2, "FPR": 2}
    pending = {}
    started, finished = defaultdict(list), defaultdict(list)
    counts = Counter()
    with gzip.open(out / "save-prefix.trace.gz", "rt") as lines:
        for line in lines:
            if "loan-auto-" not in line:
                continue
            tick, bank, kind, fields = ROW.match(line).groups()
            tick = int(tick)
            v = {k: int(i, 0) for k, i in FIELD.findall(fields)}
            sn = v["sn"]
            if kind == "loan-auto-decision":
                assert sn not in pending and v["score"] == scores[bank]
                assert v["delay"] == int(v["score"] >= 2)
                pending[sn] = tick, bank
                started[tick].append((sn, bank))
            elif kind == "loan-auto-train":
                assert pending.pop(sn) == (tick - period, bank)
                old = scores[bank]
                scores[bank] = (
                    min(3, old + 1) if v["free"] else max(0, old - 1)
                )
                assert (v["before"], v["after"]) == (old, scores[bank])
                finished[tick - period].append((sn, bank, v["free"]))
            else:
                assert kind == "loan-auto-skip" and "reason=squash" in fields
                assert pending.pop(sn) == (tick - period, bank)
                assert sn > v["boundary"]
            counts[kind] += 1
    assert not pending
    same_bank = mixed = 0
    for tick, actions in started.items():
        assert actions == sorted(actions)
        trained = finished[tick]
        if len(trained) != len(actions):
            continue
        assert [(sn, b) for sn, b, _ in trained] == actions
        for bank in scores:
            assert len({free for _, b, free in trained if b == bank}) <= 1
        same_bank += len(trained) > len({b for _, b in actions})
        mixed += len({b for _, b in actions}) > 1
    assert same_bank and mixed
    print(
        f"PASS workload AUTO {dict(counts)}; {same_bank} same-bank and "
        f"{mixed} mixed-bank decision cycles trained all owners"
    )


def verify_fault(out, nm, require_capture=False):
    with gzip.open(out / "owner-only/trace.gz", "rt") as lines:
        trace = "".join(
            s
            for s in lines
            if any(
                k in s
                for k in (
                    "save-",
                    "borrow-",
                    "load-",
                    "squash sn:",
                    "queue float P",
                    "PRF retire tid=",
                )
            )
        )
    syms = subprocess.check_output(
        [nm, "-n", out / "owner-fault.elf"], text=True
    )
    pc = int(re.search(r"^(\w+) \w owner_fault$", syms, re.M)[1], 16)

    def one(pattern):
        found = list(re.finditer(pattern, trace, re.M))
        assert len(found) == 1, (pattern, len(found))
        return found[0]

    inject = one(
        rf"^ *(\d+): \S+: FPR save-inject tid=0 sn=(\d+) owner=(\d+) "
        rf"pc={pc:#x} phys=(\d+) gen=(\d+) "
    )
    _, save, owner, p, gen = map(int, inject.groups())
    assert owner == save + 1
    retire = one(
        rf"^ *(\d+): \S+: FPR save-retire tid=0 sn={save} owner={owner}$"
    )
    resident = one(
        rf"^ *(\d+): \S+: FPR save-resident tid=0 sn={save} owner={owner} "
        rf"arch=8 phys={p} gen={gen} addr=(0x\w+)$"
    )
    if require_capture or resident.start() < retire.start():
        capture = one(
            rf"^ *(\d+): \S+: FPR save-capture tid=0 sn={save} "
            rf"sq=\d+ data=0x456$"
        )
        assert inject.start() < capture.start() < resident.start()
        assert int(capture[1]) == int(resident[1]) < int(retire[1])
    else:
        assert int(retire[1]) < int(resident[1])
    events = [
        inject,
        *sorted((retire, resident), key=lambda match: match.start()),
        one(
            rf"^ *(\d+): \S+: FPR borrow-wait tid=0 owner={owner}"
            rf" operands_ready=1$"
        ),
        one(
            rf"^ *(\d+): \S+: FPR borrow-release tid=0 save={save}"
            rf" owner={owner} operands_ready=1$"
        ),
        one(rf"^ *(\d+): \S+: FPR borrow-issue tid=0 owner={owner} phys={p}$"),
        one(
            rf"^ *(\d+): \S+: \[tid:0\] \[squash sn:{save}\]"
            rf" Squashing instructions\.$"
        ),
        one(
            rf"^ *(\d+): \S+: FPR borrow-undo tid=0 sn={owner} arch=3"
            rf" phys={p} "
            rf"restored=\d+ gen={gen} free=0$"
        ),
    ]
    pos = [e.start() for e in events]
    t = [int(e[1]) for e in events]
    assert pos == sorted(pos)
    assert t[1] < t[2] < t[3] == t[4] == t[5] < t[6] == t[7]
    assert not re.search(rf"PRF retire tid=0 sn={owner} ", trace)
    slot = resident[2]
    reload = one(
        rf"^ *(\d+): \S+: FPR load-inject tid=0 sn=(\d+) owner=\d+ "
        rf"pc=0x\w+ arch=8 new={p} addr={slot} free=0$"
    )
    assert reload.start() > pos[-1]
    fifo = re.findall(
        rf"^ *\d+: global: ((?:En|De)queue) float P{p}$",
        trace[events[0].end() : reload.start()],
        re.M,
    )
    assert fifo == ["Enqueue", "Dequeue"], fifo
    one(
        rf"FPR load-retire tid=0 sn={reload[2]} owner=\d+"
        rf" arch=8 phys={p} addr={slot}$"
    )
    log = (out / "owner-only.log").read_text()
    assert "[OK] DASICS register protection: normal" in log
    assert "because semi:ADP_Stopped_ApplicationExit." in log
    print(
        f"PASS guest owner-only squash at SAVE {save}; owner {owner} "
        f"dispatched after retirement, PR {p} returned once and reloaded"
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Trace checking requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("auto_dir", type=Path)
    parser.add_argument("edge_dir", type=Path)
    parser.add_argument("--nm", default="riscv64-linux-gnu-nm")
    parser.add_argument("--require-capture", action="store_true")
    args = parser.parse_args()
    verify_auto(args.auto_dir)
    verify_fault(args.edge_dir, args.nm, args.require_capture)
