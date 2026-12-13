# SPDX-License-Identifier: BSD-3-Clause
"""Check SAVE ownership, deferred loads, forwarding and backpressure."""

import gzip
import re
import subprocess
import sys
from collections import (
    Counter,
    defaultdict,
)
from pathlib import Path

EVENT = re.compile(r"\s*(\d+): \S+: (PRF|FPR) ([\w-]+) tid=0 (.*)")
FIELD = re.compile(r"(\w+)=(0x[\da-f]+|\d+)")
FIFO = re.compile(r"(Enqueue|Dequeue) (integer|float) P(\d+)")


def check(out, nm):
    symbols = subprocess.check_output([nm, "-n", out / "mix.elf"], text=True)
    base = int(re.search(r"^(\w+) \w context_frame$", symbols, re.M)[1], 16)
    events = defaultdict(list)
    fifo = defaultdict(list)
    redirects = []
    with gzip.open(out / "redirect/trace.gz", "rt") as trace:
        for line in trace:
            if "Squashing from TC," in line:
                redirects.append(int(line.split(":", 1)[0]))
            if m := FIFO.search(line):
                op, name, p = m.groups()
                bank = "PRF" if name == "integer" else "FPR"
                fifo[bank, int(p)].append((int(line.split(":", 1)[0]), op))
            if m := EVENT.match(line):
                tick, bank, kind, fields = m.groups()
                v = {k: int(x, 0) for k, x in FIELD.findall(fields)}
                if "sn" in v:
                    events[kind].append((int(tick), bank, v))

    def one(kind, sn):
        hits = [e for e in events[kind] if e[2]["sn"] == sn]
        assert len(hits) == 1, (kind, sn, hits)
        return hits[0]

    # Exclude the initial TC installation at reset.
    (redirect,) = (tick for tick in redirects if tick > 0)
    # Group the entire first rollback after the TC request. The guest also
    # has ordinary speculative redirects before and after this boundary.
    rollback = min(t for t, _, _ in events["save-cancel"] if t >= redirect)
    retired = {e["sn"] for _, _, e in events["retire"]}
    captured = {e["sn"] for _, _, e in events["save-capture"]}
    canceled = 0
    retained = Counter()
    for t, bank, cancel in events["save-cancel"]:
        if t != rollback:
            continue
        sn, phys = cancel["sn"], cancel["phys"]
        start, b, injected = one("save-inject", sn)
        assert start < t and b == bank and injected["phys"] == phys
        assert sn not in retired and injected["owner"] not in retired
        life = [(tick, op) for tick, op in fifo[bank, phys] if tick >= start]
        if sn not in captured:
            canceled += 1
            for name in ("resident", "free", "retain", "send", "complete"):
                assert all(e["sn"] != sn for _, _, e in events["save-" + name])
            # P is still the caller's mapping until a later reservation
            # or LEAVE. It cannot enter the ordinary free list in between.
            next_use = min(
                tick
                for tick, cls, e in events["save-inject"] + events["release"]
                if tick > t and cls == bank and e["phys"] == phys
            )
            assert not life or life[0][0] > next_use, (bank, sn, life)
            continue

        cap, b, data = one("save-capture", sn)
        moved, br, state = one("save-resident", sn)
        assert cap == moved < t and b == br == bank
        assert state["phys"] == phys and state["gen"] == injected["gen"]
        arch = state["arch"]
        word = (0x400 if bank == "PRF" else 0x500) + arch
        addr = base + (8 * (arch - 1) if bank == "PRF" else 256 + 8 * arch)
        assert data["data"] == word and state["addr"] == addr
        keep, b, held = one("save-retain", sn)
        assert keep >= redirect and b == bank and not held["translated"]
        assert held["sq"] == data["sq"] and not held.get("branch", 0)
        sent, b, req = one("save-send", sn)
        done, c, ack = one("save-complete", sn)
        assert keep < sent <= done and b == c == bank
        assert req["sq"] == ack["sq"] == held["sq"]
        assert req["retained"] == ack["retained"] == 1
        assert (req["addr"], req["data"]) == (addr, word)

        # Once the first ordinary allocation recycles P its later lifetime
        # is independent of this borrow. Count returns up to that boundary.
        free, b, freed = one("save-free", sn)
        assert free >= t and b == bank and freed["phys"] == phys
        assert life and life[0][0] >= free and life[0][1] == "Enqueue"
        assert len(life) == 1 or life[1][1] == "Dequeue"
        loads = [
            e
            for _, b, e in events["load-retire"]
            if b == bank and e["addr"] == addr
        ]
        (load,) = loads
        _, b, result = one("load-result", load["sn"])
        assert b == bank and load["arch"] == arch
        assert (result["addr"], result["value"]) == (addr, word)
        assert result["phys"] == load["phys"]
        retained[bank] += 1
    assert retained["PRF"] and retained["FPR"] and canceled, (
        retained,
        canceled,
    )
    print(
        f"PASS TC squash at tick {redirect}, retained before translation "
        f"{dict(retained)}, canceled before capture {canceled}"
    )


def check_wait(out, nm):
    """One ordinary load waits for a cold older SAVE without busy retry."""
    symbols = subprocess.check_output(
        [nm, "-n", out / "ordinary.elf"], text=True
    )
    pc = int(re.search(r"^(\w+) \w prefix_cold_load$", symbols, re.M)[1], 16)
    with gzip.open(out / "ordinary/trace.gz", "rt") as trace:
        data = trace.read()
    (load,) = re.findall(rf"PRF retire tid=0 sn=(\d+) pc={pc:#x}\b", data)
    (save,) = re.findall(r"PRF save-capture tid=0 sn=(\d+) ", data)

    def ticks(pattern):
        return list(
            map(int, re.findall(r"^ *(\d+): .*" + pattern, data, re.M))
        )

    ids = rf" tid=0 load={load} store={save}\b"
    (wait,) = ticks("backup-wait" + ids)
    (wake,) = ticks("backup-wake" + ids)
    (capture,) = ticks(rf"PRF save-capture tid=0 sn={save} ")
    (ready,) = ticks(rf"PRF save-sq tid=0 sn={save} ")
    (sent,) = ticks(rf"PRF send tid=0 sn={load} ")
    first, retry = ticks(rf"Issuing instruction PC .*\[sn:{load}\]")
    assert capture <= first < wait < wake <= ready
    assert wake <= retry < sent
    print(
        f"PASS load {load} issued twice, stalled on SAVE {save} from {wait} to {wake}"
    )


def check_triple(out, nm):
    """Three distinct SAVE identities supply one FMA before cache send."""
    symbols = subprocess.check_output(
        [nm, "-n", out / "triple.elf"], text=True
    )
    base = int(re.search(r"^(\w+) \w context_frame$", symbols, re.M)[1], 16)
    pc = int(re.search(r"^(\w+) \w first_fma$", symbols, re.M)[1], 16)
    events = defaultdict(list)
    with gzip.open(out / "triple/trace.gz", "rt") as trace:
        for line in trace:
            m = EVENT.match(line)
            if m and m[2] == "FPR":
                v = {k: int(x, 0) for k, x in FIELD.findall(m[4])}
                events[m[3]].append((int(m[1]), v))

    def one(kind, **match):
        (hit,) = (
            (t, e)
            for t, e in events[kind]
            if all(e[key] == value for key, value in match.items())
        )
        return hit

    assert len(events["save-forward"]) == len(events["load-retire"]) == 3
    (owner,) = {e["owner"] for _, e in events["load-retire"]}
    for idx, (arch, bits) in enumerate(
        (
            (8, 0x3FF0000000000000),
            (9, 0x4000000000000000),
            (18, 0x4008000000000000),
        )
    ):
        addr = base + 256 + arch * 8
        sn = owner - 3 + idx
        _, load = one(
            "load-inject", sn=sn, arch=arch, owner=owner, addr=addr, pc=pc
        )
        _, tag = one("load-backup", sn=sn, addr=addr)
        save = tag["save"]
        cap, source = one("save-capture", sn=save, data=bits)
        keep, _ = one("save-retain", sn=save, sq=source["sq"])
        fwd, _ = one(
            "save-forward",
            load=sn,
            save=save,
            va=addr,
            pa=addr,
            data=bits,
            retained=1,
            sent=0,
            sq=source["sq"],
        )
        send, _ = one("save-send", sn=save, addr=addr, data=bits, retained=1)
        done, _ = one("save-complete", sn=save, sq=source["sq"])
        assert cap < keep <= fwd < send <= done
        one("load-result", sn=sn, phys=load["new"], value=bits, addr=addr)
        one("load-retire", sn=sn, phys=load["new"], owner=owner, arch=arch)
        one("load-consumer", sn=owner, src=idx, phys=load["new"])
    print(f"PASS FMA owner {owner} used three distinct unsent SQ backups")


def check_pressure(out):
    """Require actual backpressure on SAVE, not just during guest boot."""
    saves, blocked, sent, completed = set(), set(), Counter(), Counter()
    full = False
    with gzip.open(out / "pressure/save-prefix.trace.gz", "rt") as trace:
        for line in trace:
            if m := EVENT.match(line):
                if m[3] in ("save-capture", "save-send", "save-complete"):
                    sn = int(re.search(r"\bsn=(\d+)", m[4])[1])
                    if m[3] == "save-capture":
                        saves.add(sn)
                    elif m[3] == "save-send":
                        sent[sn] += 1
                    else:
                        completed[sn] += 1
            # A SAVE is a Rename prefix, so the ordinary guest store
            # admission diagnostic does not identify its SQ stalls.
            if (
                "SQ has 0 free entries" in line
                and len(saves) - len(completed) == 16
            ):
                full = True
            if "D-Cache became blocked when writing" in line:
                sn = int(re.search(r"\[sn:(\d+)\]", line)[1])
                if sn in saves:
                    blocked.add(sn)
    assert blocked and full
    assert sent == completed == Counter(saves)
    print(
        f"PASS full SQ and {len(blocked)} blocked SAVEs with one send/ack each"
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Trace checking requires Python assertions")
    check(Path(sys.argv[1]), sys.argv[2])
    check_wait(Path(sys.argv[1]), sys.argv[2])
    check_triple(Path(sys.argv[1]), sys.argv[2])
    check_pressure(Path(sys.argv[1]))
