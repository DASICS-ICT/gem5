# SPDX-License-Identifier: BSD-3-Clause
"""Compare five complete protected runs per function, with positive savings in cycles."""

import argparse
import configparser
import csv
import json
from pathlib import Path

from elftools.elf.elffile import ELFFile

POLICIES = ("sw", "off", "0", "1", "adaptive")


def read(path):
    return json.loads(path.read_text())


def checked(value, message):
    if not value:
        raise ValueError(message)


def collect(group):
    cases = {}
    for path in group.rglob("result.json"):
        record = read(path)
        if (
            "gate_to_exit_cycles" not in record
            or "output_checks" not in record
        ):
            continue
        policy = record["policy"]
        checked(
            policy not in cases, f"Duplicate {group.name} {policy}: {path}"
        )
        cases[policy] = (path.parent, record)
    checked(
        set(cases) == set(POLICIES),
        f"{group}: missing strategies {set(POLICIES)-cases.keys()}",
    )
    return cases


def guest_cmd(cmd):
    idx = next(i for i, arg in enumerate(cmd) if arg.endswith(".elf"))
    return cmd[idx:]


def config_snapshot(case):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(case / "m5out/config.ini")
    # Identify microarchitectural parameters from the concrete instantiated objects.
    cpu_parts = [
        s
        for s in cfg.sections()
        if s == "system.cpu" or s.startswith("system.cpu.")
    ]
    cache_parts = [
        s
        for s in cfg.sections()
        if s.startswith("system.l2") or s.startswith("system.mem_ctrl")
    ]
    drop = {
        "dasicssaveprobe",
        "dasicsborrowwaitcycles",
        "dasicsadaptiveintborrow",
        "cmd",
        "cwd",
        "executable",
        "input",
        "output",
        "errout",
        "env",
    }
    return {
        (s, k): v
        for s in cpu_parts + cache_parts
        for k, v in cfg[s].items()
        if k not in drop
    }


def metrics(batch, group):
    cases = collect(group)
    _, sw = cases["sw"]
    off_path, off = cases["off"]
    expected_config = config_snapshot(off_path)
    off_cmd = read(off_path / "command.json")

    def markers(cmd):
        return dict(
            cmd[i + 1].split("=", 1)
            for i, arg in enumerate(cmd)
            if arg == "--retired-pc"
        )

    points = markers(off_cmd)
    table = []
    for policy in POLICIES:
        path, r = cases[policy]
        checked(
            bool(r["output_checks"]) and all(r["output_checks"].values()),
            f"{path}: output mismatch",
        )
        curr = config_snapshot(path)
        diffs = {
            k
            for k in (expected_config.keys() | curr.keys())
            if expected_config.get(k) != curr.get(k)
        }
        checked(not diffs, f"{path}: differing CPU/cache parameters: {diffs}")
        cmd = read(path / "command.json")
        checked(
            markers(cmd) == points, f"{path}: measurement PCs differ from off"
        )
        checked(r["calls"] == off["calls"], f"{path}: call count differs")
        if policy != "sw":
            checked(
                guest_cmd(cmd) == guest_cmd(off_cmd),
                f"{path}: guest ELF or arguments differ",
            )
        if policy in ("sw", "off"):
            checked(
                r["save_retired"] == 0 and r["load_retired"] == 0,
                f"{path}: disabled control produced a prefix",
            )
        row = {
            k: r[k]
            for k in (
                "calls",
                "gate_sum_cycles",
                "gate_to_exit_cycles",
                "whole_cycles",
                "body_borrowers",
                "body_calls_with_borrowers",
                "save_retired",
                "load_retired",
                "waited_got_ordinary",
                "adaptive_decisions",
            )
        }
        # Resolve retirees that belong to the function itself (excluding nested callees).
        body_pc = int(points["body"], 0)
        with Path(guest_cmd(cmd)[0]).open("rb") as elf:
            table_ = ELFFile(elf).get_section_by_name(".symtab")
            sizes = {
                s["st_size"]
                for s in table_.iter_symbols()
                if s["st_value"] == body_pc
                and s["st_info"]["type"] == "STT_FUNC"
                and s["st_size"] > 0
            }
            if not sizes and group.name == "fallback":
                sizes = {
                    table_.get_symbol_by_name("b_fallback_end")[0]["st_value"]
                    - body_pc
                }
        checked(len(sizes) == 1, f"{path}: missing or ambiguous body extent")
        with (path / "committed-borrowers.csv").open() as f:
            owners = list(csv.DictReader(f))
        direct = sum(
            int(x["in_B"])
            and body_pc
            <= int(x["borrower_pc"], 0)
            < body_pc + next(iter(sizes))
            for x in owners
        )
        row.update(
            direct_borrowers=direct,
            workload=group.name,
            policy=policy,
            mean_window=r["gate_sum_cycles"] / r["calls"],
            window_saved_vs_sw=sw["gate_sum_cycles"] - r["gate_sum_cycles"],
            window_saved_vs_off=off["gate_sum_cycles"] - r["gate_sum_cycles"],
            exit_saved_vs_sw=sw["gate_to_exit_cycles"]
            - r["gate_to_exit_cycles"],
            exit_saved_vs_off=off["gate_to_exit_cycles"]
            - r["gate_to_exit_cycles"],
            evidence=str(path.relative_to(batch)),
        )
        table.append(row)
    return table


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "groups", nargs="*", default=["setup", "chroma", "fallback"]
    )
    p.add_argument(
        "--batch",
        type=Path,
        default=Path.cwd(),
        help="Root of a completed real-functions run",
    )
    p.add_argument(
        "--out",
        type=Path,
        help="CSV destination (default: BATCH/comparison.csv)",
    )
    args = p.parse_args()
    table = [
        row
        for name in args.groups
        for row in metrics(args.batch, args.batch / name)
    ]
    target = args.out or args.batch / "comparison.csv"
    fields = [
        "workload",
        "policy",
        "calls",
        "gate_sum_cycles",
        "mean_window",
        "gate_to_exit_cycles",
        "whole_cycles",
        "window_saved_vs_sw",
        "window_saved_vs_off",
        "exit_saved_vs_sw",
        "exit_saved_vs_off",
        "save_retired",
        "load_retired",
        "body_borrowers",
        "direct_borrowers",
        "body_calls_with_borrowers",
        "waited_got_ordinary",
        "adaptive_decisions",
        "evidence",
    ]
    with target.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(table)
    print(f"{len(table)} checked rows -> {target}")
