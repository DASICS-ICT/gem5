# SPDX-License-Identifier: BSD-3-Clause
"""Pair committed guest instructions and their SAVE/LOAD prefixes by SN."""

import configparser
import csv
import gzip
import re
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from run import LENGTHS

WARMUP = 4


def pressure_metrics(sym, by_pc, events, issue, origin, owner, save):
    """Count only retired guest instructions, using the SAVE as the cutoff."""

    def instructions(start, end):
        return [by_pc[pc] for pc in range(sym[start], sym[end], 4)]

    early = instructions("early_pressure", "second_divides")
    writes = early + instructions("pressure", "borrower")
    chain = instructions("chain_start", "chain_end")
    assert len(writes) == 22
    assert sym["pressure"] - sym["second_divides"] == 5 * 4
    start = events["rename", owner][0]
    cutoff = events["save-retire", save][0]
    injected, fields = events["save-inject", save]
    assert events["reject", owner][0] == injected
    assert events["rename", owner][1]["new"] == fields["phys"]
    assert all(("reject", sn) not in events for sn in writes)

    # The commit return occurs after Rename's allocations. A register
    # returned at S-1 can first be allocated at S, not strictly before S.
    returns = []
    for sn in writes:
        tick, phys = events["return", sn]
        assert phys == events["rename", sn][1]["old"]
        assert tick == events["retire", sn][0] + 1
        if tick >= start:
            returns.append((tick, phys))
    renamed = [sn for sn in chain if events["rename", sn][0] < cutoff]
    if owner == by_pc[sym["borrower"]]:
        assert len(renamed) <= len(returns)
        for sn, (tick, phys) in zip(renamed, returns):
            cycle, fields = events["rename", sn]
            assert tick < cycle and phys == fields["new"]

    def writeback(sn):
        cycle, phys = events["writeback", sn]
        assert phys == events["rename", sn][1]["new"]
        assert events["rename", sn][0] <= issue[sn] < cycle
        assert cycle <= events["retire", sn][0]
        return cycle

    completed = [writeback(sn) for sn in chain]
    prev = by_pc[sym["borrower"]]
    for sn in chain:
        assert writeback(prev) <= issue[sn]
        old_phys = events["rename", sn][1]["old"]
        assert events["rename", prev][1]["new"] == old_phys
        prev = sn
    metrics = dict(
        owner_rename=start - origin,
        owner_wb=writeback(owner) - origin,
        last_div_retire=events["retire", by_pc[sym["pressure"] - 4]][0]
        - origin,
        returns_before_save=sum(t < cutoff for t, _ in returns),
        available_before_save=sum(t + 1 < cutoff for t, _ in returns),
        renamed_before_save=len(renamed),
        issued_before_save=sum(issue[sn] < cutoff for sn in chain),
        wb_before_save=sum(t < cutoff for t in completed),
        wb_at_save=sum(t == cutoff for t in completed),
        dep_wb=completed[0] - origin if chain else None,
        last_wb=writeback(prev) - origin,
    )
    # D(R+1) is the first add beyond the R ordinary registers available
    # before SAVE retirement. Track any further gaps up to the last add.
    r = metrics["available_before_save"]
    if r < len(returns):
        metrics["next_free_from_save"] = returns[r][0] + 1 - cutoff
    if r < len(chain):
        sn = chain[r]
        metrics.update(
            next_rename_from_save=events["rename", sn][0] - cutoff,
            next_issue_from_save=issue[sn] - cutoff,
            next_rejects=events.get(("reject", sn), (0, 0))[1],
            tail_gaps=issue[chain[-1]] - issue[sn] - (len(chain) - r - 1),
        )
    # Keep the same two PCs for comparison with the original 0/8 run.
    for i in (8, 9):
        if i <= len(chain):
            sn = chain[i - 1]
            metrics[f"dep{i}_rename"] = events["rename", sn][0] - origin
            metrics[f"dep{i}_issue"] = issue[sn] - origin
            metrics[f"dep{i}_wb"] = completed[i - 1] - origin
            metrics[f"dep{i}_rejects"] = events.get(("reject", sn), (0, 0))[1]
    return metrics


def read_trace(folder):
    config = configparser.ConfigParser(interpolation=None)
    config.read(folder / "config.ini")
    cpu = config["system.cpu"]
    assert [
        int(cpu[k])
        for k in ("numROBEntries", "numPhysIntRegs", "numPhysFloatRegs")
    ] == [128, 56, 160]
    period = config.getint(cpu["clk_domain"], "clock")
    assert period == 500 and int((folder / "exit-code").read_text()) == 0
    sym = {}
    for line in (folder.parent / "symbols.txt").read_text().splitlines():
        addr, _, name = line.split()
        sym[name] = int(addr, 16)
    length = int(folder.parent.name)
    split = re.fullmatch(r"early-(\d+)", folder.parent.parent.name)
    if split:
        assert cpu["commitToRenameDelay"] == "1"
        assert cpu["dasicsMaxPendingBorrows"] == "0 0"
        early = int(split[1])
        assert sym["second_divides"] - sym["early_pressure"] == 4 * early
    assert sym["chain_end"] - sym["chain_start"] == 4 * length
    assert sym["borrower"] == 0x80003088 and sym["first_use"] == 0x80001030
    with gzip.open(folder / "events.gz", "rt") as trace:
        data = trace.read()
    data = data[data.index("PRF protect tid=0") - 100000 :]
    retired = {}
    issue = {}
    events = {}
    wb = None
    for line in data.splitlines():
        if "PRF " in line:
            match = re.search(r"PRF ([a-z0-9-]+) tid=0 (.*)", line)
            if not match:
                continue
            kind = match[1]
            # Accept the bank-wide trace name and the original s0 archive.
            if kind == "save-forward":
                kind = "s0-forward"
            if kind not in (
                "save-inject",
                "save-retire",
                "save-resident",
                "save-capture",
                "borrow-release",
                "borrow-issue",
                "load-retire",
                "load-result",
                "load-consumer",
                "retire",
                "rename",
                "s0-forward",
                "reject",
                "protect",
                "release",
            ):
                continue
            fields = dict(re.findall(r"(\w+)=(0x[\da-f]+|\d+)", match[2]))
            key = {
                "borrow-release": "save",
                "borrow-issue": "owner",
                "s0-forward": "load",
            }.get(kind, "sn")
            sn = int(fields[key])
            tick = int(line.split(":", 1)[0])
            assert tick % period == 0
            if kind == "reject":
                if split and fields["need"] == "1" and fields["free"] == "0":
                    first, count = events.get((kind, sn), (tick // period, 0))
                    events[kind, sn] = first, count + 1
                continue
            if kind == "retire":
                retired[sn] = int(fields["pc"], 0)
            if kind != "rename":
                assert (kind, sn) not in events
            events[kind, sn] = tick // period, fields
        elif "Thread 0: Issuing instruction PC " in line:
            sn = int(re.search(r"\[sn:(\d+)\]", line)[1])
            issue.setdefault(sn, int(line.split(":", 1)[0]) // period)
        elif split and "regreturn tid=0 bank=int" in line:
            match = re.search(r"phys=(\d+) reason=commit sn=(\d+)", line)
            if match:
                sn = int(match[2])
                tick = int(line.split(":")[0])
                assert ("return", sn) not in events and tick % period == 0
                events["return", sn] = tick // period, match[1]
        elif split and "Sending instructions to commit, [sn:" in line:
            # The following scoreboard update identifies the completed
            # destination. An IEW send alone does not prove readiness.
            sn = int(re.search(r"\[sn:(\d+)\]", line)[1])
            wb = int(line.split(":")[0]), sn
        elif split and wb and "Setting Destination Register" in line:
            dest = re.search(r"Register (\d+) \(integer\)", line)
            if dest:
                tick, sn = wb
                assert tick == int(line.split(":")[0]) and tick % period == 0
                events["writeback", sn] = tick // period, dest[1]

    def when(kind, sn):
        return events[kind, sn][0]

    def value(kind, sn, key):
        return int(events[kind, sn][1][key], 0)

    saves = {
        int(f["owner"]): sn
        for (k, sn), (_, f) in events.items()
        if k == "save-retire"
    }
    loads = {
        int(f["owner"]): sn
        for (k, sn), (_, f) in events.items()
        if k == "load-retire"
    }
    prefixes = set(saves.values()) | set(loads.values())
    guest = [(sn, pc) for sn, pc in retired.items() if sn not in prefixes]
    starts = [i for i, (_, pc) in enumerate(guest) if pc == sym["roi_start"]]
    assert len(starts) == 36 and len(saves) == len(loads), folder
    empty_checks = [
        sn for sn, pc in guest if pc == sym.get("check_empty_slot")
    ]
    rows = []
    for n, start in enumerate(starts, 1):
        expected = [sym[key] for key in ("roi_start", "protect", "gate_call")]
        expected += list(range(sym["callee_entry"], sym["chain_end"] + 4, 4))
        expected += [sym["return_gate"], sym["first_use"]]
        window = guest[start : start + len(expected)]
        assert [pc for sn, pc in window] == expected, (folder, n)
        by_pc = {pc: sn for sn, pc in window}
        first = by_pc[sym["first_use"]]
        # The first shortage can move into the chain during warmup. Keep
        # the actual owner for warmup, but reject any drift in measured calls.
        owners = [sn for sn, pc in window if sn in saves]
        origin = when("retire", window[0][0])
        if n == 1 and not owners:
            # Require the cold, no-loan path to restore the protected
            # mapping and take the guest's initial zero-slot check.
            assert len(saves) == len(starts) - 1 and first not in loads
            assert len(empty_checks) == 1
            assert first < empty_checks[0] < guest[starts[1]][0]
            protect = by_pc[sym["protect"]]
            leave = by_pc[sym["return_gate"]]
            assert value("protect", protect, "arch") == 8
            assert value("release", leave, "arch") == 8
            phys = value("protect", protect, "phys")
            assert value("release", leave, "phys") == phys
            row = dict(
                length=length,
                variant=folder.name,
                call=n,
                origin=origin,
                cycles=when("retire", first) - origin,
            )
            if split:
                row["early_writes"] = early
            rows.append(row)
            continue
        if n == 1:
            assert len(saves) == len(starts) and not empty_checks
        (owner,) = owners
        if not split or n > WARMUP:
            assert owner == by_pc[sym["borrower"]], (folder, n, retired[owner])
        last = by_pc[sym["chain_end"] - 4]
        save, load = saves[owner], loads[first]
        assert value("save-inject", save, "pc") == retired[owner]
        assert value("save-inject", save, "gen") == by_pc[sym["protect"]]
        assert (
            value("save-inject", save, "free") == 0
            and value("save-resident", save, "arch") == 8
        )
        assert (
            value("save-capture", save, "data")
            == value("load-result", load, "value")
            == 0x401
        )
        assert (
            value("save-resident", save, "addr")
            == value("load-result", load, "addr")
            == sym["context_frame"] + 56
        )
        assert value("load-consumer", first, "phys") == value(
            "load-result", load, "phys"
        )
        assert value("borrow-release", save, "owner") == owner
        assert when("borrow-issue", owner) == issue[owner]
        gate = "save-retire" if folder.name == "retire" else "save-capture"
        assert when(gate, save) <= when("borrow-release", save) <= issue[owner]
        if folder.name == "capture":
            assert when("save-capture", save) == when("save-resident", save)
        row = dict(
            length=length,
            variant=folder.name,
            call=n,
            origin=origin,
            owner_sn=owner,
            save_sn=save,
            load_sn=load,
            forward=int(("s0-forward", load) in events),
        )
        metrics = dict(
            capture=when("save-capture", save),
            save_retire=when("save-retire", save),
            owner_issue=issue[owner],
            owner_retire=when("retire", owner),
            last_issue=issue[last],
            last_retire=when("retire", last),
            b_return=when("retire", by_pc[sym["chain_end"]]),
            leave=when("retire", by_pc[sym["return_gate"]]),
            load_result=when("load-result", load),
            load_retire=when("retire", load),
            cycles=when("retire", first),
        )
        row.update({k: v - origin for k, v in metrics.items()})
        dep = by_pc[sym["chain_start"]]
        row["dep_rename"] = when("rename", dep) - origin if length else None
        row["dep_issue"] = issue[dep] - origin if length else None
        if split:
            row.update(
                early_writes=early,
                owner_pc=hex(retired[owner]),
                owner_phys=value("save-inject", save, "phys"),
            )
            row.update(
                pressure_metrics(
                    sym, by_pc, events, issue, origin, owner, save
                )
            )
        rows.append(row)
    return rows


def write_rows(path, rows):
    with path.open("w", newline="") as stream:
        fields = dict.fromkeys(key for row in rows for key in row)
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def report(root):
    cases = sorted(
        (p for p in root.glob("early-*/*") if p.is_dir()),
        key=lambda p: (int(p.parent.name[6:]), int(p.name)),
    )
    if not cases:
        cases = [root / str(n) for n in LENGTHS]
    folders = [p / v for p in cases for v in ("retire", "capture")]
    with ProcessPoolExecutor(max_workers=min(12, len(folders))) as pool:
        records = list(pool.map(read_trace, folders))
    write_rows(root / "calls.csv", [r for rows in records for r in rows])
    out = []
    for old, new in zip(records[::2], records[1::2]):
        sample = old[WARMUP]
        item = {"length": sample["length"]}
        if "early_writes" in sample:
            item["early_writes"] = sample["early_writes"]
        for key in list(sample)[7:]:
            if key in ("early_writes", "owner_pc", "owner_phys"):
                continue
            if sample[key] is None:
                item[key + "_old"] = item[key + "_new"] = None
                continue
            for name, group in (("old", old), ("new", new)):
                item[key + "_" + name] = statistics.mean(
                    x[key] for x in group[WARMUP:]
                )
        item["saved"] = item["cycles_old"] - item["cycles_new"]
        item["saved_pct"] = 100 * item["saved"] / item["cycles_old"]
        if "early_writes" in item:
            deltas = [
                a["cycles"] - b["cycles"]
                for a, b in zip(old[WARMUP:], new[WARMUP:])
            ]
            item.update(
                pairs=len(deltas), min_saved=min(deltas), max_saved=max(deltas)
            )
        out.append(item)
    write_rows(root / "paired.csv", out)
    for r in out:
        print(r)


if __name__ == "__main__":
    report(Path(sys.argv[1]))
