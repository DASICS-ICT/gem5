# SPDX-License-Identifier: BSD-3-Clause
"""Time and verify one real mainSort input with one bounded-wait policy."""

import argparse
import configparser
import csv
import filecmp
import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

from elftools.elf.elffile import ELFFile

BATCH = Path(__file__).resolve().parent
SORT = Path(os.environ["DASICS_REAL_BATCH"]).resolve() / "bzip-main-sort"
ELF = SORT / "build/hw.elf"
BIN = BATCH / "delay-source/build/RISCV_DASICS/gem5.opt"
MARKERS = (
    "sort_gate",
    "gate_call",
    "b_main_sort",
    "gate_return",
    "gate_ret",
    "sort_assert_fail",
)
BUFFERS = ("block.bin", "quadrant.bin", "ptr.bin", "budget.bin", "ftab.bin")
FIELDS = (
    "numROBEntries",
    "numPhysIntRegs",
    "numPhysFloatRegs",
    "numThreads",
    "dasicsNumBorrowCandidates",
    "dasicsBorrowWaitCycles",
)
DATASETS = {"program": ("input.program", "5"), "dryer": ("dryer.jpg", "2")}
EXIT = re.compile(
    r"^Exiting @ tick (\d+) because exiting with last active thread context\. Guest exit code: 0$",
    re.M,
)
EVENT = re.compile(r"^(\d+): .*?retired pc=(0x[0-9a-f]+)\b")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_json(p):
    return json.loads(p.read_text())


def rows(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def one_stat(path, name):
    found = re.findall(
        "^" + re.escape(name) + r"\s+(\d+)\b", path.read_text(), re.M
    )
    require(len(found) == 1, f"{path}: expected one {name}")
    return int(found[0])


def markers():
    with ELF.open("rb") as f:
        symbols = ELFFile(f).get_section_by_name(".symtab")

        def sym(k):
            return symbols.get_symbol_by_name(k)[0]

        pcs = {k: sym(k)["st_value"] for k in MARKERS}
        pcs["original_reject_instruction"] = pcs["b_main_sort"] + 0xBA
        lo, hi = (
            sym(k)["st_value"]
            for k in ("__dasics_untrusted_start", "__dasics_untrusted_end")
        )
        return pcs, lo, hi


def marker_events(path):
    with path.open() as f:
        for line in f:
            m = EVENT.match(line)
            if m:
                yield int(m[1]), int(m[2], 16)


def verify(dataset, policy):
    dest = BATCH / dataset / policy
    prior = SORT if dataset == "program" else SORT / "dryer"
    before = prior / "runs" / ("off" if policy == "off" else "on")
    old = read_json(before / "raw-summary.json")
    cfg = configparser.ConfigParser(interpolation=None)
    out, work = dest / "m5out", dest / "work"
    require(cfg.read(out / "config.ini"), "missing config.ini")
    cpu = cfg["system.cpu"]
    require(
        [cpu.getint(k) for k in FIELDS]
        == [96, 128, 160, 1, 31, 0 if policy == "off" else int(policy)],
        "O3 parameters changed",
    )
    require(
        cpu.getboolean("dasicsSaveProbe") == (policy != "off"),
        "incorrect borrow flag",
    )
    require(
        Path(cfg["system.cpu.workload"]["executable"]).samefile(ELF),
        "guest ELF changed",
    )
    period = cfg[cpu["clk_domain"]].getint("clock")
    require(period == 500, "unexpected frequency")
    end = EXIT.findall((dest / "gem5.log").read_text())
    require(len(end) == 1, "guest execution did not complete normally")
    end = int(end[0])

    def cycles(start, stop):
        q, r = divmod(stop - start, period)
        require(r == 0 and q >= 0, "invalid timing interval")
        return q

    for name in BUFFERS:
        require(
            filecmp.cmp(
                work / name, prior / "capture/after" / name, shallow=False
            ),
            f"QEMU reference differs: {name}",
        )
    require(
        (work / "stdout").read_bytes()
        == (before / "work/stdout").read_bytes(),
        "guest stdout differs",
    )
    pcs, lo, hi = markers()
    counts = read_json(out / "retired-pcs.json")
    require(
        counts == read_json(before / "m5out/retired-pcs.json"),
        "guest marker execution counts differ",
    )
    seen = Counter()
    stamps = {}
    for t, pc in marker_events(out / "retire.log"):
        seen[pc] += 1
        stamps[pc] = t
    require(
        all(seen[v] == counts[k] for k, v in pcs.items()),
        "unequal PC trace and counters",
    )
    require(
        counts["original_reject_instruction"] == old["hotretire"] == 124995
        and counts["sort_assert_fail"] == 0,
        "incomplete sort",
    )
    gate = stamps[pcs["sort_gate"]]
    ret = stamps[pcs["gate_ret"]]
    require(
        gate == old["stats"]["sort_gate"],
        "execution changed before gate entry",
    )
    for key in ("simInsts", "system.cpu.commitStats0.numInsts"):
        require(
            one_stat(out / "stats.txt", key)
            == one_stat(before / "m5out/stats.txt", key),
            f"{key} differs",
        )
    count = one_stat(out / "stats.txt", "system.cpu.numCycles")
    if policy in ("off", "0"):
        require(
            count
            == one_stat(before / "m5out/stats.txt", "system.cpu.numCycles"),
            "baseline cycle count differs",
        )
        require(
            list(marker_events(out / "retire.log"))
            == list(marker_events(before / "m5out/retire.log")),
            "baseline marker timestamps differ",
        )
        for key in ("prefix-events.csv", "borrower-retire.csv"):
            require(
                filecmp.cmp(out / key, before / "m5out" / key, shallow=False),
                f"baseline prefix evidence differs: {key}",
            )
    armed = read_json(out / "prefix-armed.json")
    marks = read_json(out / "prefix-checkpoints.json")
    events = rows(out / "prefix-events.csv")
    require(
        armed["start_tick"] == 0
        and marks[-1]["events"] == len(events)
        and marks[-1]["tick"] == end,
        "incomplete observer",
    )
    injections, retired = {}, {}
    for e in events:
        sn, owner, t = int(e["sn"]), int(e["owner"]), int(e["tick"])
        identity = (owner, e["pc"], e["bank"], e["kind"], e["arch"])
        if e["stage"] == "inject":
            require(
                sn not in injections and sn < owner,
                "duplicate or invalid prefix",
            )
            injections[sn] = identity, t
        else:
            require(
                e["stage"] == "retire"
                and sn in injections
                and sn not in retired
                and injections[sn][0] == identity
                and injections[sn][1] <= t,
                "prefix retirement mismatch",
            )
            retired[sn] = identity, t
    saves = {
        identity[0]: (identity, t)
        for identity, t in retired.values()
        if identity[3] == "SAVE"
    }
    owners = rows(out / "borrower-retire.csv")
    require(
        len({o["sn"] for o in owners}) == len(owners),
        "duplicate borrower retirement",
    )
    body = 0
    for o in owners:
        identity, t = saves[int(o["sn"])]
        require(
            identity[1:3] == (o["pc"], o["bank"]) and t <= int(o["tick"]),
            "borrower precedes or mismatches SAVE",
        )
        body += lo <= int(o["pc"], 0) < hi
    if policy == "off":
        require(
            not events and not owners, "disabled borrowing generated an event"
        )
    qbytes = sum((work / k).stat().st_size for k in BUFFERS)
    summary = dict(
        dataset=dataset,
        policy=policy,
        status="PASS",
        gate_to_exit_cycles=cycles(gate, end),
        gate_cycles=cycles(gate, ret),
        post_return_cycles=cycles(ret, end),
        whole_program_cycles=count,
        save_injected=sum(i[0][3] == "SAVE" for i in injections.values()),
        save_retired=len(saves),
        load_injected=sum(i[0][3] == "LOAD" for i in injections.values()),
        load_retired=sum(i[0][3] == "LOAD" for i in retired.values()),
        body_borrowers=body,
        all_retired_borrowers=len(owners),
        qemu_bytes=qbytes,
        hot_retire=counts["original_reject_instruction"],
    )
    require(
        summary["gate_cycles"] + summary["post_return_cycles"]
        == summary["gate_to_exit_cycles"],
        "window sum",
    )
    if policy in ("0", "off"):
        d = read_json(prior / "comparison.json")["cycles"]
        for k in (
            "gate_to_guest_exit_cycles",
            "gate_cycles",
            "whole_program_cycles",
        ):
            require(
                d[k]["off" if policy == "off" else "on"]
                == summary[
                    (
                        "gate_to_exit_cycles"
                        if k == "gate_to_guest_exit_cycles"
                        else k
                    )
                ],
                "archived baseline differs",
            )
    tmp = dest / "result.tmp"
    tmp.write_text(json.dumps(summary, indent=2) + "\n")
    tmp.replace(dest / "result.json")
    print(json.dumps(summary), flush=True)


def run(dataset, policy):
    dest = BATCH / dataset / policy
    dest.mkdir(parents=True, exist_ok=False)
    work = dest / "work"
    work.mkdir()
    prior = SORT if dataset == "program" else SORT / "dryer"
    filename, arg = DATASETS[dataset]
    (work / filename).symlink_to(
        (prior / "runs/on/work" / filename).resolve(strict=True)
    )
    cmd = [
        str(BIN),
        "--listener-mode=off",
        f'--outdir={dest/"m5out"}',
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
    for name, pc in markers()[0].items():
        cmd += ["--retired-pc", f"{name}={pc:#x}"]
    cmd += [str(ELF), filename, arg]
    env = os.environ | dict(
        MAINSORT_BORROW_POLICY=policy,
        DASICS_BORROW_WAIT_LOG=str(dest / "wait.csv"),
    )
    (dest / "command.json").write_text(json.dumps(cmd, indent=2) + "\n")
    with (dest / "gem5.log").open("w") as log:
        subprocess.run(
            cmd,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=5400,
        )
    verify(dataset, policy)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=DATASETS)
    parser.add_argument("policy", choices=["off"] + [str(i) for i in range(9)])
    parser.add_argument("--verify-only", action="store_true")
    a = parser.parse_args()
    (verify if a.verify_only else run)(a.dataset, a.policy)
