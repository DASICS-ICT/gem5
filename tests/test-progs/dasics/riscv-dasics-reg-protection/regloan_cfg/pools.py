# SPDX-License-Identifier: BSD-3-Clause
"""Exercise per-bank loan policies on a mixed GPR/FPR bare-metal workload."""

import argparse
import configparser
import gzip
import re
import subprocess
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
SUITE = HERE.parent / "src"
CONFIG = HERE.parents[1] / "riscv-dasics-save-prefix/src/config.py"
CASES = ((0, 0), (15, 0), (0, 15), (1, 3), (3, 1), (14, 3), (3, 14), (14, 14))
ROW = re.compile(r"^\s*(\d+): \S+: (PRF|FPR) ([\w-]+) (.*)")
FIELDS = re.compile(r"(\w+)=(0x[0-9a-fA-F]+|\d+)")


def check_trace(out, policies):
    def require(condition, text):
        if not condition:
            raise ValueError(f"{out}: {text}")

    config = configparser.ConfigParser(interpolation=None)
    config.read(out / "config.ini")
    cpu = config["system.cpu"]
    clock = config[cpu["clk_domain"]].getint("clock")
    require(
        [
            cpu.getint(k)
            for k in ("numROBEntries", "numPhysIntRegs", "numPhysFloatRegs")
        ]
        == [128, 56, 48],
        "incorrect register-pressure model",
    )
    events = defaultdict(dict)
    retired = {}
    scores = {"PRF": 2, "FPR": 2}
    with gzip.open(out / "trace.gz", "rt") as stream:
        for line in stream:
            match = ROW.match(line)
            if not match:
                continue
            tick, bank, kind, fields = match.groups()
            tick = int(tick)
            data = {k: int(v, 0) for k, v in FIELDS.findall(fields)}
            if kind == "retire":
                retired[data["sn"]] = data["pc"]
                continue
            if kind not in (
                "save-inject",
                "save-retire",
                "load-retire",
                "rename",
                "loan-off",
                "loan-wait-start",
                "loan-auto-decision",
                "loan-auto-train",
            ):
                continue
            sn = data["owner"] if kind == "save-inject" else data["sn"]
            group = events[bank, kind]
            if kind == "loan-off":
                if data["free"] == 0 and data["sq_free"] > 0:
                    group.setdefault(sn, (tick, data))
                continue
            require(sn not in group, f"duplicate {kind} for {sn}")
            group[sn] = tick, data
            if kind == "loan-auto-decision":
                require(
                    policies[bank] == 14
                    and scores[bank] == data["score"]
                    and data["delay"] == int(scores[bank] >= 2),
                    f"incorrect AUTO decision for {bank} owner {sn}",
                )
            elif kind == "loan-auto-train":
                start, _ = events[bank, "loan-auto-decision"][sn]
                new = max(
                    0, min(3, scores[bank] + (1 if data["free"] else -1))
                )
                require(
                    start + clock == tick
                    and data["before"] == scores[bank]
                    and data["after"] == new,
                    f"incorrect AUTO training for {sn}",
                )
                scores[bank] = new

    for bank, policy in policies.items():
        saves = events[bank, "save-inject"]
        if policy == 15:
            require(
                not saves and not events[bank, "load-retire"],
                f"{bank} disabled",
            )
            normal = events[bank, "rename"]
            completed = [
                sn
                for sn, (tick, candidate) in events[bank, "loan-off"].items()
                if sn in normal
                and retired.get(sn) == candidate["pc"]
                and normal[sn][0] > tick
                and normal[sn][1]["new"] != candidate["phys"]
            ]
            require(
                completed,
                f"no retired ordinary allocation after disabling {bank}",
            )
            continue

        owners = []
        for sn, (tick, save) in saves.items():
            if retired.get(sn) != save["pc"]:
                continue
            require(
                save["sn"] in events[bank, "save-retire"],
                f"missing SAVE for {sn}",
            )
            owners.append(sn)
            delay = policy
            if policy == 14:
                decision, choice = events[bank, "loan-auto-decision"][sn]
                delay = choice["delay"]
                require(
                    tick == decision + delay * clock,
                    f"incorrect AUTO loan for {sn}",
                )
            if delay:
                start, wait = events[bank, "loan-wait-start"][sn]
                require(
                    wait["delay"] == delay and tick == start + delay * clock,
                    f"incorrect fixed wait for {sn}",
                )
        require(
            owners and events[bank, "load-retire"],
            f"missing retired {bank} loan",
        )
        if policy == 14:
            choices = {
                r["delay"]
                for _, r in events[bank, "loan-auto-decision"].values()
            }
            require(
                choices == {0, 1} and events[bank, "loan-auto-train"],
                f"{bank} learning did not exercise both choices",
            )
        else:
            require(
                not events[bank, "loan-auto-decision"], f"{bank} used AUTO"
            )


def run_case(root, gem5, g, f):
    case = root / f"g{g}-f{f}"
    case.mkdir(parents=True, exist_ok=False)
    elf = case / "pools.elf"
    subprocess.run(
        [
            "riscv64-linux-gnu-gcc",
            "-march=rv64imafdc_zicsr",
            "-mabi=lp64d",
            "-nostdlib",
            "-nostartfiles",
            "-static",
            "-no-pie",
            "-Wl,--build-id=none",
            f"-DG_POLICY={g}",
            f"-DF_POLICY={f}",
            "-I",
            SUITE,
            f"-Wl,-T,{SUITE / 'link.ld'}",
            HERE / "pools.S",
            "-o",
            elf,
        ],
        check=True,
    )
    out = case / "m5out"
    log = case / "sim.log"
    with log.open("w") as stream:
        subprocess.run(
            [
                gem5,
                "--listener-mode=off",
                f"--outdir={out}",
                "--debug-flags=O3RegPressure",
                "--debug-file=trace.gz",
                CONFIG,
                "--float-regs",
                "48",
                elf,
            ],
            cwd=case,
            stdout=stream,
            stderr=subprocess.STDOUT,
            timeout=90,
            check=True,
        )
    if "[OK] DASICS register protection: normal" not in log.read_text():
        raise ValueError(f"Guest failed: {log}")
    check_trace(out, {"PRF": g, "FPR": f})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("gem5", type=Path)
    args = parser.parse_args()
    with ThreadPoolExecutor(max_workers=len(CASES)) as pool:
        tasks = [
            pool.submit(
                run_case, args.output.resolve(), args.gem5.resolve(), g, f
            )
            for g, f in CASES
        ]
        for task in tasks:
            task.result()
    print("PASS mixed integer and floating loan policies")
