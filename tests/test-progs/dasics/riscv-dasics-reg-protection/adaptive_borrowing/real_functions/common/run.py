# SPDX-License-Identifier: BSD-3-Clause
"""Run a real protected function and pair its caller, SAVE, and owner retirements."""

import argparse
import configparser
import csv
import filecmp
import json
import os
import re
import runpy
import subprocess
from bisect import bisect_right
from collections import Counter
from pathlib import Path

from elftools.elf.elffile import ELFFile

MODEL = Path(os.environ["DASICS_ADAPTIVE_BATCH"]).resolve()
SIM = MODEL / "adaptive-source/build/RISCV_DASICS/gem5.opt"


def check(value, detail):
    if not value:
        raise ValueError(detail)


def resolve(elf, value):
    try:
        return int(value, 0)
    except ValueError:
        table = elf.get_section_by_name(".symtab")
        matches = {
            int(e["st_value"])
            for e in table.get_symbol_by_name(value) or []
            if e["st_shndx"] != "SHN_UNDEF"
        }
        check(
            len(matches) == 1,
            f"Missing or ambiguous ELF symbol {value}: {matches}",
        )
        return matches.pop()


def functions_in(elf, lo, hi):
    table = elf.get_section_by_name(".symtab")
    return sorted(
        (int(s["st_value"]), int(s["st_value"] + s["st_size"]), s.name)
        for s in table.iter_symbols()
        if s["st_info"]["type"] == "STT_FUNC"
        and lo <= s["st_value"] < hi
        and s["st_size"] > 0
    )


def dump(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def readcsv(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def writecsv(path, fields, rows):
    with path.open("w", newline="") as f:
        out = csv.DictWriter(f, fieldnames=fields)
        out.writeheader()
        out.writerows(rows)


def analyze(a, points, lo, hi, symbols):
    case, work, policy = a.case, a.work, a.policy
    out = case / "m5out"
    lines = (case / "gem5.log").read_text()
    exits = re.findall(
        r"^Exiting @ tick (\d+) because exiting with last active thread context\. Guest exit code: 0$",
        lines,
        re.M,
    )
    check(len(exits) == 1, "Missing successful guest exit")
    exit_tick = int(exits[0])
    checks = {}
    for pair in a.check_file:
        path, ref = pair.split("=", 1)
        checks[path] = filecmp.cmp(work / path, ref, shallow=False)
        check(checks[path], f"Guest output {path} differs from {ref}")
    config = configparser.ConfigParser(interpolation=None)
    config.read(out / "config.ini")
    cpu = config["system.cpu"]
    check(
        [
            cpu.getint(k)
            for k in (
                "numThreads",
                "numROBEntries",
                "numPhysIntRegs",
                "numPhysFloatRegs",
                "dasicsNumBorrowCandidates",
                "dasicsBorrowWaitCycles",
            )
        ]
        == [1, 96, 128, 160, 31, int(policy == "1")],
        "CPU/policy resources differ",
    )
    check(
        cpu.getboolean("dasicsSaveProbe") == (policy in ("0", "1", "adaptive"))
        and cpu.getboolean("dasicsAdaptiveIntBorrow")
        == (policy == "adaptive"),
        "Unexpected policy",
    )
    check(
        config[cpu["clk_domain"]].getint("clock") == 500
        and config["system.cpu.workload"]["executable"] == str(a.elf),
        "Unexpected clock or executable",
    )
    counts = json.loads((out / "retired-pcs.json").read_text())
    check(
        all(counts[k] == a.calls for k in ("start", "body", "end")),
        f"Marker counts differ from {a.calls}: {counts}",
    )
    events = []
    pattern = re.compile(r"^\s*(\d+):.*?retired pc=(0x[0-9a-f]+)")
    with (out / "retire.log").open() as f:
        for line in f:
            m = pattern.match(line)
            if m:
                events.append((int(m[1]), int(m[2], 16)))
    windows = []
    started = entered = None
    for tick, pc in events:
        if pc == points["start"]:
            check(started is None, f"Nested window at {tick}")
            started = tick
        if pc == points["body"]:
            check(
                started is not None and entered is None,
                f"Body outside window at {tick}",
            )
            entered = tick
        if pc == points["end"]:
            check(
                started is not None
                and entered is not None
                and started <= entered <= tick,
                f"Unmatched end at {tick}",
            )
            check(
                (tick - started) % 500 == 0,
                "Fractional cycle in retire window",
            )
            windows.append(
                dict(
                    call=len(windows) + 1,
                    start_tick=started,
                    body_tick=entered,
                    end_tick=tick,
                    cycles=(tick - started) // 500,
                )
            )
            started = entered = None
    check(
        len(windows) == a.calls and started is None,
        "Missing completed windows",
    )
    starts = [w["start_tick"] for w in windows]
    raw = readcsv(out / "prefix-events.csv")
    last = json.loads((out / "prefix-checkpoints.json").read_text())[-1]
    check(
        json.loads((out / "prefix-armed.json").read_text())["start_tick"] == 0
        and last["events"] == len(raw)
        and last["tick"] == exit_tick,
        "Incomplete raw prefix trace",
    )
    injected, retired, saved = {}, set(), {}
    totals = Counter()
    for event in raw:
        sn = int(event["sn"])
        owner = int(event["owner"])
        tick = int(event["tick"])
        identity = (
            owner,
            event["pc"],
            event["bank"],
            event["arch"],
            event["kind"],
        )
        k, s = event["kind"], event["stage"]
        check(
            k in ("LOAD", "SAVE") and s in ("inject", "retire"),
            "Unknown prefix",
        )
        if s == "inject":
            check(sn not in injected, f"Duplicate injected prefix {sn}")
            injected[sn] = (identity, tick)
        else:
            check(
                sn in injected
                and sn not in retired
                and injected[sn][0] == identity
                and injected[sn][1] <= tick,
                f"Unpaired prefix {sn}",
            )
            retired.add(sn)
            if k == "SAVE":
                check(owner not in saved, f"Duplicate SAVE for owner {owner}")
                saved[owner] = event
        totals[k, s] += 1

    pairs = []
    owners = set()
    for owner in readcsv(out / "borrower-retire.csv"):
        sn, tick, pc = (
            int(owner["sn"]),
            int(owner["tick"]),
            int(owner["pc"], 16),
        )
        check(sn not in owners and sn in saved, f"Unmatched owner {sn}")
        sv = saved[sn]
        owners.add(sn)
        check(
            (sv["pc"], sv["bank"]) == (owner["pc"], owner["bank"])
            and int(sv["tick"]) <= tick,
            "SAVE/owner mismatch",
        )
        i = bisect_right(starts, tick) - 1
        body = lo <= pc < hi
        if body:
            check(
                i >= 0 and tick <= windows[i]["end_tick"],
                "B borrower outside any call",
            )
        containing = [
            (first, last, name)
            for first, last, name in symbols
            if first <= pc < last
        ]
        direct = any(
            first == points["body"] for first, last, name in containing
        )
        name = "|".join(label for _, _, label in containing) or (
            "<unknown>" if body else "<outside>"
        )
        pairs.append(
            dict(
                owner_sn=sn,
                borrower_pc=owner["pc"],
                bank=owner["bank"],
                destination=owner["dest"],
                target_function=int(direct),
                owner_function=name,
                saved_reg=sv["arch"],
                save_sn=sv["sn"],
                save_retire_tick=sv["tick"],
                owner_retire_tick=tick,
                in_B=int(body),
                call=(i + 1 if body else ""),
            )
        )
    if policy in ("off", "sw"):
        check(
            not raw and not owners,
            "Borrowing occurred with borrowing disabled",
        )
    wait = case / "wait.csv"
    wait_events = (
        Counter(r["event"] for r in readcsv(wait))
        if wait.exists()
        else Counter()
    )
    decisions = []
    if (case / "adaptive.csv").exists():
        decisions = [
            r
            for r in readcsv(case / "adaptive.csv")
            if r["event"] == "decision"
        ]
    if decisions:
        check(policy == "adaptive", "Unexpected adaptive feedback")
        replay = runpy.run_path(str(MODEL / "verify-adaptive.py"))["replay"]
        replay(readcsv(case / "adaptive.csv"))
    check((exit_tick - starts[0]) % 500 == 0, "Non-integral exit interval")
    text = (out / "stats.txt").read_text()

    def stat(name):
        values = re.findall(r"^" + re.escape(name) + r"\s+(\d+)\b", text, re.M)
        check(len(values) == 1, f"Missing or ambiguous stat {name}")
        return int(values[0])

    fields = [
        "owner_sn",
        "borrower_pc",
        "bank",
        "destination",
        "saved_reg",
        "save_sn",
        "save_retire_tick",
        "owner_retire_tick",
        "in_B",
        "call",
        "target_function",
        "owner_function",
    ]
    writecsv(case / "committed-borrowers.csv", fields, pairs)
    writecsv(case / "windows.csv", list(windows[0]), windows)
    b_rows = [r for r in pairs if r["in_B"]]
    result = dict(
        policy=policy,
        calls=len(windows),
        first_gate_tick=starts[0],
        guest_exit_tick=exit_tick,
        gate_sum_cycles=sum(w["cycles"] for w in windows),
        gate_to_exit_cycles=(exit_tick - starts[0]) // 500,
        whole_cycles=stat("system.cpu.numCycles"),
        sim_insts=stat("simInsts"),
        output_checks=checks,
        whole_program_rename_full_events=stat(
            "system.cpu.rename.fullRegistersEvents"
        ),
        save_injected=totals["SAVE", "inject"],
        save_retired=totals["SAVE", "retire"],
        load_injected=totals["LOAD", "inject"],
        load_retired=totals["LOAD", "retire"],
        all_retired_borrowers=len(owners),
        body_borrowers=len(b_rows),
        direct_borrowers=sum(r["target_function"] for r in b_rows),
        unresolved_body_borrowers=sum(
            r["owner_function"] == "<unknown>" for r in b_rows
        ),
        body_calls_with_borrowers=len({r["call"] for r in b_rows}),
        saved_without_retired_owner=len(saved.keys() - owners),
        waited_got_ordinary=wait_events["ordinary"],
        adaptive_decisions=len(decisions),
    )
    dump(case / "result.json", result)
    print(json.dumps(result), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--policy", choices=["sw", "off", "0", "1", "adaptive"], required=True
    )
    for key in ("case", "work", "elf"):
        p.add_argument(
            "--" + key, type=lambda s: Path(s).resolve(), required=True
        )
    for key in ("start", "end", "body"):
        p.add_argument("--" + key, required=True)
    p.add_argument("--body-low", default="__dasics_untrusted_start")
    p.add_argument("--body-high", default="__dasics_untrusted_end")
    p.add_argument("--calls", type=int, required=True)
    p.add_argument("--mark", action="append", default=[])
    p.add_argument("--check-file", action="append", required=True)
    p.add_argument("--analyze-only", action="store_true")
    p.add_argument("guest_args", nargs=argparse.REMAINDER)
    a = p.parse_args()
    check(a.check_file, "Supply at least one independent reference output")
    check(
        a.work.is_dir() and a.elf.is_file() and a.calls > 0,
        "Missing input or invalid call count",
    )
    with a.elf.open("rb") as stream:
        elf = ELFFile(stream)
        points = {
            key: resolve(elf, getattr(a, key))
            for key in ("start", "end", "body")
        }
        for pair in a.mark:
            k, v = pair.split("=", 1)
            check(k not in points, "Duplicate marker")
            points[k] = resolve(elf, v)
        lo, hi = resolve(elf, a.body_low), resolve(elf, a.body_high)
        symbols = functions_in(elf, lo, hi)
        check(
            lo <= points["body"] < hi and points["start"] != points["end"],
            "Invalid B interval or boundaries",
        )
    a.case.mkdir(parents=True, exist_ok=True)
    if not a.analyze_only:
        check(
            not (a.case / "m5out").exists(),
            "Existing m5out; use --analyze-only for completed cases or fresh run directory",
        )
        args = a.guest_args[1:] if a.guest_args[:1] == ["--"] else a.guest_args
        cmd = [
            str(SIM),
            "--listener-mode=off",
            f"--outdir={a.case/'m5out'}",
            "--debug-flags=PcCountTracker",
            "--debug-file=retire.log",
            str(MODEL / "config.py"),
            "--workdir",
            str(a.work),
            "--stdout",
            str(a.work / "stdout"),
            "--stderr",
            str(a.work / "stderr"),
        ]
        for k, v in points.items():
            cmd.extend(("--retired-pc", f"{k}={v:#x}"))
        cmd.extend((str(a.elf), *args))
        env = os.environ | {
            "MAINSORT_ADAPTIVE_POLICY": a.policy,
            "DASICS_ADAPTIVE_LOG": str(a.case / "adaptive.csv"),
            "DASICS_BORROW_WAIT_LOG": str(a.case / "wait.csv"),
        }
        dump(a.case / "command.json", cmd)
        with (a.case / "gem5.log").open("w") as log:
            subprocess.run(
                cmd,
                cwd=a.work,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
                check=True,
            )
    analyze(a, points, lo, hi, symbols)


if __name__ == "__main__":
    main()
