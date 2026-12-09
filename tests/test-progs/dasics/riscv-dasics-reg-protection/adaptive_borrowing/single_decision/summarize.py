# SPDX-License-Identifier: BSD-3-Clause
"""Compare one ordinary-only instruction with a shared, all-immediate control."""

import argparse
import configparser
import csv
import filecmp
import json
import re
from pathlib import Path

from prepare_targets import (
    SPEC,
    rows,
)

PREFIX = "m5out/prefix-events.csv"
OWNER = "m5out/borrower-retire.csv"


def check(value, detail):
    if not value:
        raise ValueError(detail)


def value(row, key):
    return int(row[key], 0)


def data(path):
    return json.loads(path.read_text())


def only(items, description):
    check(len(items) == 1, f"Expected exactly one {description}: {items}")
    return items[0]


def cycles(delta):
    quotient, remainder = divmod(delta, 500)
    check(remainder == 0, f"Fractional cycle: {delta} ticks")
    return quotient


def retired_markers(case):
    pattern = re.compile(r"^\s*(\d+):.*?retired pc=(0x[0-9a-f]+) count=(\d+)")
    return [
        match.groups()
        for line in (case / "m5out/retire.log").read_text().splitlines()
        if (match := pattern.match(line))
    ]


class Run:
    def __init__(self, path):
        self.path = path
        self.result = data(path / "result.json")
        self.windows = rows(path / "windows.csv")
        self.marker_events = retired_markers(path)
        self.wait = rows(path / "wait.csv")
        self.prefix = rows(path / PREFIX)
        self.owner = rows(path / OWNER)
        self.target = (
            rows(path / "target.csv") if (path / "target.csv").exists() else []
        )
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(path / "m5out/config.ini")
        cpu = cfg["system.cpu"]
        resources = [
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
        check(
            resources == [1, 96, 128, 160, 31, 0]
            and cpu.getboolean("dasicsSaveProbe")
            and not cpu.getboolean("dasicsAdaptiveIntBorrow")
            and cfg[cpu["clk_domain"]].getint("clock") == 500,
            f"{path}: full v5_full or background decision policy changed",
        )
        check(
            self.result["output_checks"]
            and all(self.result["output_checks"].values()),
            f"{path}: output check failed",
        )
        check(
            self.result["calls"] == len(self.windows),
            f"{path}: missing windows",
        )

    def check_guest_output(self, reference):
        for name in self.result["output_checks"]:
            check(
                filecmp.cmp(
                    self.path / "work" / name, reference / name, shallow=False
                ),
                f"{self.path}: guest output differs from the common QEMU reference: {name}",
            )

    def selected(self, sn, pc):
        same = [r for r in self.target if value(r, "sn") == sn]
        check(
            same and all(value(r, "pc") == pc for r in same),
            f"{self.path}: target PC/SN mismatch",
        )
        return same


def verify_control(original, control):
    for item in ("windows", "marker_events", "wait", "prefix", "owner"):
        check(
            getattr(original, item) == getattr(control, item),
            f"{control.path}: original differs for {item}",
        )
    for field in (
        "calls",
        "first_gate_tick",
        "gate_sum_cycles",
        "gate_to_exit_cycles",
        "guest_exit_tick",
        "sim_insts",
        "whole_cycles",
        "save_retired",
        "load_retired",
        "output_checks",
    ):
        check(
            original.result[field] == control.result[field],
            f"{control.path}: changed {field}",
        )


def gate_baselines(directory, control):
    """Use the original paired software and hardware gates as external baselines."""
    policies = ("0", "sw", "off")
    measured = {}
    settings = {}
    for policy in policies:
        case = directory / policy
        result = data(case / "result.json")
        cmd = data(case / "command.json")
        marks = dict(
            x.split("=", 1)
            for i, x in enumerate(cmd)
            if i and cmd[i - 1] == "--retired-pc"
        )
        elf_index = next(i for i, x in enumerate(cmd) if x.endswith(".elf"))
        elf = Path(cmd[elf_index]).name
        # Read the local copy even when the recorded command names another host.
        work = (
            case / "work"
            if directory.name == "chroma"
            else directory / f"work-{policy}"
        )
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(case / "m5out/config.ini")
        cpu = cfg["system.cpu"]
        geometry = tuple(
            cpu.getint(k)
            for k in (
                "numThreads",
                "numROBEntries",
                "numPhysIntRegs",
                "numPhysFloatRegs",
            )
        )
        check(
            geometry == (1, 96, 128, 160)
            and cfg[cpu["clk_domain"]].getint("clock") == 500,
            "Unmatched historical v5_full resources",
        )
        check(
            cpu.getboolean("dasicsSaveProbe") == (policy == "0")
            and not cpu.getboolean("dasicsAdaptiveIntBorrow"),
            f"Wrong historical gate policy {policy}",
        )
        check(
            result["calls"] == control.result["calls"]
            and result["output_checks"] == control.result["output_checks"],
            "Unmatched historic call count or outputs",
        )
        for filename, passed in result["output_checks"].items():
            check(
                passed
                and filecmp.cmp(
                    work / filename,
                    directory / "ref" / "work" / filename,
                    shallow=False,
                ),
                f"{case}: historical result differs from the common QEMU reference",
            )
        elapsed = cycles(result["guest_exit_tick"] - result["first_gate_tick"])
        check(
            elapsed == result["gate_to_exit_cycles"],
            "Unmatched historical exit interval",
        )
        measured[policy] = elapsed
        settings[policy] = (elf, cmd[elf_index + 1 :], marks)
    check(
        settings["0"] == settings["off"]
        and settings["sw"][0] != settings["0"][0]
        and settings["sw"][1:] == settings["0"][1:],
        "Historical gate measurement PCs, policy ELF, or official input differ",
    )
    check(
        measured["0"] == control.result["gate_to_exit_cycles"],
        "Immediate control does not reproduce historical run",
    )
    return measured["sw"], measured["off"]


def before(rows_, tick, sn, owner_key):
    # In-order Rename issues any same-edge earlier allocation before this owner.
    return [
        r
        for r in rows_
        if value(r, "tick") < tick
        or (value(r, "tick") == tick and value(r, owner_key) < sn)
    ]


def verify_pair_prefix(control, other, target, eligible_a, eligible_b):
    call = value(target, "call")
    sn = value(target, "owner_sn")
    tick = value(target, "first_eligible_tick")
    check(
        control.windows[: call - 1] == other.windows[: call - 1],
        "Earlier call timings differ",
    )
    check(
        [r for r in control.marker_events if int(r[0]) < tick]
        == [r for r in other.marker_events if int(r[0]) < tick],
        "Pre-intervention retirement markers differ",
    )
    a, b = control.windows[call - 1], other.windows[call - 1]
    for name in ("start_tick", "body_tick"):
        check(
            a[name] == b[name] and value(a, name) <= tick,
            f"Call starts or target coverage differ: {name}",
        )
    check(
        before(control.wait, tick, sn, "owner_sn")
        == before(other.wait, tick, sn, "owner_sn"),
        "Pre-intervention allocation decisions differ (including same-cycle older owners)",
    )
    check(
        before(control.prefix, tick, sn, "owner")
        == before(other.prefix, tick, sn, "owner"),
        "Pre-intervention SAVE/LOAD events differ",
    )
    check(
        before(control.owner, tick, sn, "sn")
        == before(other.owner, tick, sn, "sn"),
        "Pre-intervention retired borrowers differ",
    )
    for key in (
        "sn",
        "tick",
        "pc",
        "arch",
        "candidate_arch",
        "candidate_phys",
        "free",
    ):
        check(
            value(eligible_a, key) == value(eligible_b, key),
            f"First opportunity differs: {key}",
        )
    check(
        value(eligible_a, "tick") == tick
        and value(eligible_a, "free") == 0
        and value(eligible_a, "arch") == value(target, "dest")
        and value(eligible_a, "candidate_arch") == value(target, "saved_reg"),
        "Wrong first opportunity",
    )


def selected_outcome(run, target, immediate):
    sn, pc = value(target, "owner_sn"), value(target, "pc")
    events = run.selected(sn, pc)
    eligible = only(
        [r for r in events if r["event"] == "eligible"], f"eligible {sn}"
    )
    terminal = only(
        [r for r in events if r["event"] in ("retire", "squash")],
        f"terminal for {sn}",
    )
    saved = [
        r
        for r in run.prefix
        if value(r, "owner") == sn and r["kind"] == "SAVE"
    ]
    rename = [r for r in events if r["event"] == "rename"]
    check(len(rename) <= 1, "Target was renamed twice")
    if rename:
        if not immediate:
            check(
                value(rename[0], "free") >= 1,
                "Ordinary allocation observed without a free integer register",
            )
        check(
            value(rename[0], "borrowed") == int(immediate)
            and value(rename[0], "dest_phys") >= 0,
            "Wrong type of destination allocation",
        )
    if immediate:
        save = only(
            [r for r in saved if r["stage"] == "retire"],
            "committed target SAVE",
        )
        borrower = only(
            [r for r in run.owner if value(r, "sn") == sn], "retired borrower"
        )
        check(
            len(saved) == 2
            and value(save, "sn") == value(target, "save_sn")
            and value(save, "tick") == value(target, "save_retire_tick"),
            "Immediate SAVE differs from baseline",
        )
        check(
            terminal["event"] == "retire"
            and value(terminal, "tick")
            == value(target, "owner_retire_tick")
            == value(borrower, "tick"),
            "Immediate owner differs from baseline",
        )
        check(
            rename
            and value(rename[0], "dest_phys")
            == value(eligible, "candidate_phys"),
            "Wrong borrowed phys",
        )
    else:
        check(
            not saved and not any(value(r, "sn") == sn for r in run.owner),
            "Ordinary-only owner borrowed",
        )
    if terminal["event"] == "retire":
        check(
            rename
            and value(eligible, "tick")
            <= value(rename[0], "tick")
            <= value(terminal, "issue_tick")
            <= value(terminal, "tick"),
            f"Out-of-order Rename/Issue/Retire observations for {sn}",
        )
    return eligible, (rename[0] if rename else None), terminal


def compare(control, other, target):
    call, sn, pc = (value(target, k) for k in ("call", "owner_sn", "pc"))
    for run, expected_sn in ((control, 0), (other, sn)):
        env = data(run.path / "environment.json")
        check(
            int(env["DASICS_WAIT_SN"], 0) == expected_sn
            and int(env["DASICS_TARGET_PC"], 0) == pc
            and env["MAINSORT_ADAPTIVE_POLICY"] == "0",
            "Intervention must affect only the selected owner",
        )
        if expected_sn:
            check(
                env["DASICS_TARGET_SNS"] == str(expected_sn),
                "Unexpected additional treatment owners",
            )
    a, ar, at = selected_outcome(control, target, True)
    b, br, bt = selected_outcome(other, target, False)
    verify_pair_prefix(control, other, target, a, b)
    # Only the target may skip borrowing. Other SAVE effects downstream can
    # change with the resulting schedule. Ordinary x=0 has no wait starts.
    for run in (control, other):
        check(
            all(
                r["event"] == "save" or value(r, "owner_sn") == sn
                for r in run.wait
            ),
            f"{run.path}: unselected owner used a non-immediate strategy",
        )
    check(
        control.result["sim_insts"] == other.result["sim_insts"],
        "Architectural instruction count changed",
    )
    check(
        control.result["first_gate_tick"] == other.result["first_gate_tick"],
        "First call start mismatch",
    )
    e = value(a, "tick")
    ordinary_retire = bt if bt["event"] == "retire" else None
    reference_index = value(at, "pc_retirement_index")
    check(reference_index > 0, "Missing same-PC retirement index")
    if ordinary_retire:
        check(
            value(ordinary_retire, "pc_retirement_index") == reference_index,
            "Same dynamic SN retired at a different same-PC ordinal",
        )
    equivalent = ordinary_retire
    if not equivalent:
        replays = [
            r
            for r in other.target
            if r["event"] == "refetch_retire"
            and value(r, "pc") == pc
            and value(r, "pc_retirement_index") == reference_index
            and value(r, "tick") >= value(bt, "tick")
            and value(r, "tick") <= value(other.windows[call - 1], "end_tick")
        ]
        check(len(replays) <= 1, "Multiple refetched architectural matches")
        equivalent = replays[0] if replays else None

    window_a, window_b = control.windows[call - 1], other.windows[call - 1]
    exit_a, exit_b = (
        control.result["guest_exit_tick"],
        other.result["guest_exit_tick"],
    )
    row = dict(
        workload=target["workload"],
        call=call,
        pc=hex(pc),
        owner_sn=sn,
        eligible_tick=e,
        candidate_arch=value(a, "candidate_arch"),
        candidate_phys=value(a, "candidate_phys"),
        retire_index=reference_index,
        wait_disposition=(
            "retired_same_owner"
            if ordinary_retire
            else (
                "squashed_refetch_matched"
                if equivalent
                else "squashed_no_match"
            )
        ),
        immediate_dest_phys=value(ar, "dest_phys"),
        wait_dest_phys=value(br, "dest_phys") if br else "",
        immediate_eligible_to_rename=cycles(value(ar, "tick") - e),
        ordinary_grant_delay_cycles=(
            cycles(value(br, "tick") - e) if br else ""
        ),
        immediate_eligible_to_issue=cycles(value(at, "issue_tick") - e),
        wait_eligible_to_issue=(
            cycles(value(ordinary_retire, "issue_tick") - e)
            if ordinary_retire
            else ""
        ),
        own_issue_saved_cycles=(
            cycles(
                value(ordinary_retire, "issue_tick") - value(at, "issue_tick")
            )
            if ordinary_retire
            else ""
        ),
        immediate_eligible_to_retire=cycles(value(at, "tick") - e),
        wait_eligible_to_retire=(
            cycles(value(ordinary_retire, "tick") - e)
            if ordinary_retire
            else ""
        ),
        own_retire_saved_cycles=(
            cycles(value(ordinary_retire, "tick") - value(at, "tick"))
            if ordinary_retire
            else ""
        ),
        matched_retire_sn=value(equivalent, "sn") if equivalent else "",
        arch_retire_saved_cycles=(
            cycles(value(equivalent, "tick") - value(at, "tick"))
            if equivalent
            else ""
        ),
        immediate_call_cycles=value(window_a, "cycles"),
        wait_call_cycles=value(window_b, "cycles"),
        call_saved_cycles=value(window_b, "cycles")
        - value(window_a, "cycles"),
        immediate_eligible_to_exit=cycles(exit_a - e),
        wait_eligible_to_exit=cycles(exit_b - e),
        immediate_gate_to_exit=control.result["gate_to_exit_cycles"],
        wait_gate_to_exit=other.result["gate_to_exit_cycles"],
        exit_saved_cycles=cycles(exit_b - exit_a),
        immediate_save_retired=control.result["save_retired"],
        wait_save_retired=other.result["save_retired"],
        immediate_load_retired=control.result["load_retired"],
        wait_load_retired=other.result["load_retired"],
    )
    check(
        row["exit_saved_cycles"]
        == row["wait_gate_to_exit"] - row["immediate_gate_to_exit"],
        "Exit difference does not reconcile",
    )
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--batch",
        type=Path,
        required=True,
        help="Single-decision experiment directory",
    )
    parser.add_argument(
        "--reference",
        type=Path,
        required=True,
        help="Baseline real-functions experiment directory",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="CSV destination (default: BATCH/comparison.csv)",
    )
    args = parser.parse_args()
    targets = rows(args.batch / "targets.csv")
    check(len(targets) == 8, "Expected exactly eight targets")
    results = []
    for workload, (pc, calls, _, _) in SPEC.items():
        selected = [r for r in targets if r["workload"] == workload]
        check(
            tuple(value(r, "call") for r in selected) == tuple(calls)
            and all(value(r, "pc") == int(pc, 0) for r in selected),
            f"Unexpected selections: {workload}",
        )
        control = Run(args.batch / workload / "immediate")
        qemu_work = args.reference / workload / "ref/work"
        control.check_guest_output(qemu_work)
        verify_control(Run(args.reference / workload / "0"), control)
        sw_exit, off_exit = gate_baselines(args.reference / workload, control)
        for target in selected:
            other = Run(args.batch / workload / f"wait-{target['call']}")
            other.check_guest_output(qemu_work)
            row = compare(control, other, target)
            row.update(
                software_gate_to_exit=sw_exit,
                hardware_off_gate_to_exit=off_exit,
                immediate_saved_vs_software=sw_exit
                - row["immediate_gate_to_exit"],
                wait_saved_vs_software=sw_exit - row["wait_gate_to_exit"],
            )
            check(
                row["immediate_saved_vs_software"]
                - row["wait_saved_vs_software"]
                == row["exit_saved_cycles"],
                "Software comparator and single-action difference do not reconcile",
            )
            results.append(row)
    out = args.output or args.batch / "comparison.csv"
    tmp = out.with_suffix(".tmp")
    with tmp.open("w", newline="") as fp:
        wr = csv.DictWriter(fp, fieldnames=results[0], lineterminator="\n")
        wr.writeheader()
        wr.writerows(results)
    tmp.replace(out)
    print(
        "Eight comparisons passed. Positive deltas mean immediate borrowing finished earlier."
    )
    for row in results:
        print(
            row["workload"],
            row["call"],
            row["pc"],
            row["wait_disposition"],
            row["own_retire_saved_cycles"],
            row["call_saved_cycles"],
            row["exit_saved_cycles"],
        )


if __name__ == "__main__":
    main()
