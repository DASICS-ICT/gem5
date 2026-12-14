# SPDX-License-Identifier: BSD-3-Clause
"""Validate three existing zero-loan workloads under OFF, R0U and C0U."""

import configparser
import csv
import datetime
import filecmp
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from collections import Counter
from concurrent.futures import (
    ThreadPoolExecutor,
    as_completed,
)
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODEL = HERE.parent / "model"
BINARY = MODEL / "build/RISCV_DASICS/gem5.opt"
REFERENCE = HERE.parents[1] / "20261211-concurrent-save-01/pressure/new/zero"
WORK = {
    "bwaves": ("bwaves.in", 139392),
    "calculix": ("beampic.inp", 93148),
    "soplex": ("test.mps", 9596),
}
POLICIES = ("OFF", "R0U", "C0U")
WINDOW_KEYS = (
    "call_pc",
    "occurrence",
    "start",
    "b_return_to_gate",
    "gate_ret",
    "caller",
    "to_gate",
    "to_gate_ret",
    "to_caller",
)
PERIOD = 500
RETIRE = re.compile(rb"^\s*(\d+): .*?retired pc=(0x\w+) count=(\d+)")


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def read(path):
    return json.loads(path.read_text())


def save(path, data):
    with path.open("x") as f:
        json.dump(data, f, indent=2)
        f.write("\n")


def protocol(name):
    ref = REFERENCE / name / "on"
    ev = read(ref / "evidence.json")
    old = read(Path(ev["source"]) / "result.json")
    assert old["status"] == "PASS" and old["guest_exit_code"] == 0
    record = read(ref / "command.json")
    assert record["returncode"] == 0
    cmd = record["command"]
    args = cmd[cmd.index("--workdir") :]
    elf = Path(next(x for x in args if x.endswith(".elf")))
    assert (
        elf.is_file()
        and " ".join(args[args.index(str(elf)) :]) == ev["guest_argv"]
    )
    assert ev["guest_cwd"] == record["environment"]["PRESSURE_GUEST_CWD"]
    assert Path(ev["guest_cwd"]).is_dir()
    source, count = WORK[name]
    assert ev["row"]["calls"] == ev["retired_pcs"]["gate_leave"] == count
    assert set(ev["retired_pcs"]) == set(old["targets"])
    assert all(
        (ref / "work" / k).is_file() for k in [source, *ev["same_outputs"]]
    )
    return ref, ev, old["targets"], args, elf


def preflight():
    for name in WORK:
        ref, ev, targets, args, elf = protocol(name)
        symbols = subprocess.check_output(
            ["riscv64-linux-gnu-nm", elf], text=True
        )
        size = re.search(
            r"^([0-9a-f]+) A __dasics_context_size$", symbols, re.M
        )
        assert size and int(size[1], 16) == 512, name
        expected = {
            args[i + 1].split("=")[0]: int(args[i + 1].split("=")[1], 0)
            for i, flag in enumerate(args)
            if flag == "--retired-pc"
        }
        assert expected == targets
        for fn in ev["same_outputs"]:
            assert filecmp.cmp(
                ref / "work" / fn, Path(ev["guest_cwd"]) / fn, shallow=False
            )
        print(
            "preflight",
            name,
            ev["row"]["calls"],
            "calls",
            len(targets),
            "markers",
        )


def launch(batch, name, mode):
    path = batch / mode / name
    work = path / "work"
    work.mkdir(parents=True)
    ref, ev, _, args, _ = protocol(name)
    inp = WORK[name][0]
    shutil.copyfile(ref / "work" / inp, work / inp)
    for flag in ("--workdir", "--stdout", "--stderr"):
        i = args.index(flag) + 1
        args[i] = str(
            work if flag == "--workdir" else work / Path(args[i]).name
        )
    command = [
        str(BINARY),
        "--listener-mode=off",
        f"--outdir={path}/m5out",
        "--debug-flags=PcCountTracker",
        "--debug-file=retire.gz",
        str(HERE / "observe.py"),
        *args,
    ]
    settings = dict(
        ZERO_POLICY=mode,
        ZERO_PROBE=str(batch / "probe"),
        ZERO_GUEST_CWD=ev["guest_cwd"],
        XK_RELEASE="retire" if mode == "R0U" else "capture",
        XK_X="0",
        XK_K="unlimited",
        XK_LOG=str(path / "xk.csv"),
    )
    save(
        path / "command.json",
        dict(
            command=command,
            environment=settings,
            started=now(),
            host_cwd=str(work),
            reference=str(ref),
        ),
    )
    print(now(), "start", name, mode)
    rc = 127
    with (path / "gem5.log").open("x") as stream:
        print(now(), "start", name, mode, file=stream, flush=True)
        try:
            rc = subprocess.run(
                command,
                env=os.environ | settings,
                cwd=work,
                stdout=stream,
                stderr=subprocess.STDOUT,
            ).returncode
        finally:
            print(now(), "finish", "exit", rc, file=stream)
            (path / "exit-code").write_text(f"{rc}\n")
    if rc:
        raise RuntimeError(
            f"{name}/{mode}: gem5 exit {rc}, see {path}/gem5.log"
        )
    row = verify(path, name, mode, emit=True)
    print(now(), "verified", name, mode, row["roi_cycles"])
    return row


def windows(trace, targets):
    inverse = {pc: key for key, pc in targets.items()}
    assert len(inverse) == len(targets)
    active = None
    seen = Counter()
    with gzip.open(trace, "rb") as src:
        for line in src:
            m = RETIRE.match(line)
            if not m:
                continue
            tick, pc, occurrence = (int(x, 0) for x in m.groups())
            name = inverse[pc]
            seen[name] += 1
            assert seen[name] == occurrence and tick % PERIOD == 0
            if name.startswith("call_"):
                assert active is None
                active = (
                    "resume" if name == "call_site" else "resume_" + name[5:]
                )
                caller, serial, start = hex(pc), occurrence, tick
                ret = restored = None
            elif name == "gate_return":
                assert active and ret is None
                ret = tick
            elif name == "gate_ret":
                assert active and ret is not None and restored is None
                restored = tick
            elif name == "resume" or name.startswith("resume_"):
                assert active == name and serial == occurrence
                assert start <= ret <= restored <= tick
                active = None
                yield (
                    caller,
                    serial,
                    start,
                    ret,
                    restored,
                    tick,
                    (ret - start) // PERIOD,
                    (restored - start) // PERIOD,
                    (tick - start) // PERIOD,
                )
    assert active is None
    assert seen == Counter(read(trace.parent / "retired-pcs.json"))


def check_config(path, mode, ev, elf):
    ini = configparser.ConfigParser(interpolation=None)
    with (path / "m5out/config.ini").open() as stream:
        ini.read_file(stream)
    cpu = ini["system.cpu"]
    assert not ini["root"].getboolean("full_system")
    assert ini["system"]["mem_mode"] == "timing"
    assert ini["system.workload"].getboolean("dasics_init")
    assert ini[cpu["clk_domain"]].getint("clock") == PERIOD
    assert cpu["type"] == "BaseO3CPU"
    assert cpu.getboolean("dasicsSaveProbe") == (mode != "OFF")
    assert cpu["dasicsMaxPendingBorrows"] == "0 0"
    for key, value in dict(
        numThreads=1,
        numROBEntries=96,
        numPhysIntRegs=128,
        numPhysFloatRegs=160,
        dasicsNumBorrowCandidates=31,
        LQEntries=56,
        SQEntries=32,
        renameWidth=4,
        commitWidth=8,
        issueWidth=16,
        fetchWidth=16,
        dispatchWidth=4,
        wbWidth=16,
        decodeWidth=4,
    ).items():
        assert cpu.getint(key) == value, (key, cpu.get(key))
    proc = ini["system.cpu.workload"]
    assert proc["cmd"] == ev["guest_argv"] and proc["cwd"] == ev["guest_cwd"]
    assert proc["env"] == "LC_ALL=C OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1"
    assert Path(proc["executable"]).samefile(elf)
    mapping = ini[ini["system"]["redirect_paths"]]
    assert mapping["host_paths"].rstrip("/") == str(path / "work")
    assert mapping["app_path"].rstrip("/") == proc["cwd"]
    assert all(
        Path(proc[key]).parent == path / "work" for key in ("output", "errout")
    )
    release = "retire" if mode == "R0U" else "capture"
    with (path / "xk.csv").open() as fp:
        stamp = fp.readline().strip()
        enabled = int(mode != "OFF")
        expected = f"# release={release} x=0 k=unlimited enabled={enabled}"
        assert stamp == expected, stamp
        reader = csv.DictReader(fp)
        assert "event" in reader.fieldnames
        counts = Counter(r["event"] for r in reader)
        # The budget ledger and the independent pipeline probes must agree.
        for event in ("reserve", "charge", "refund", "keep", "drain", "issue"):
            assert not counts[event], (path, event, counts[event])
        return counts


def verify(path, name, mode, emit=False):
    ref, ev, targets, _, elf = protocol(name)
    assert (path / "exit-code").read_text().strip() == "0"
    trace = path / "m5out"
    log = (path / "gem5.log").read_text()
    matches = re.findall(
        r"^Exiting @ tick (\d+) because exiting with last active "
        r"thread context\. Guest exit code: 0$",
        log,
        re.M,
    )
    assert len(matches) == 1
    tick = int(matches[0])
    events = check_config(path, mode, ev, elf)
    assert read(trace / "prefix-armed.json") == {
        "start_tick": 0,
        "listeners": ["system.cpu.Rename", "system.cpu.Commit"],
    }
    (snap,) = read(trace / "prefix-checkpoints.json")
    assert snap == dict(
        events=0, tick=tick, cause="exiting with last active thread context"
    )
    with (trace / "prefix-events.csv").open() as fp:
        prefixes = csv.DictReader(fp)
        assert "stage" in prefixes.fieldnames and "kind" in prefixes.fieldnames
        assert not list(prefixes)
    assert read(trace / "retired-pcs.json") == ev["retired_pcs"]
    for file in ev["same_outputs"]:
        actual = path / "work" / file
        expected = ref / "work" / file
        assert not actual.samefile(expected) and filecmp.cmp(
            actual, expected, shallow=False
        ), file
    fields = {
        k: int(v)
        for k, v in re.findall(
            r"^(finalTick|system.cpu.numCycles|simInsts)\s+(\d+)",
            (trace / "stats.txt").read_text(),
            re.M,
        )
    }
    assert tick == fields["finalTick"] and tick % PERIOD == 0
    # CPU accounting may include wake-up adjustments. Compare each
    # observable against its own archived value for this exact guest.
    assert tick == ev["row"]["full_exit_tick"]
    assert fields["system.cpu.numCycles"] == ev["row"]["whole_cycles"]
    old_stats = (ref / "m5out/stats.txt").read_text()
    assert (
        int(re.search(r"^simInsts\s+(\d+)", old_stats, re.M)[1])
        == fields["simInsts"]
    )
    totals = [0, 0, 0]
    count = 0
    stream = (
        gzip.open(path / "windows.csv.gz", "xt", newline="") if emit else None
    )
    if stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(WINDOW_KEYS)
    try:
        for record in windows(trace / "retire.gz", targets):
            if not count:
                first_tick = record[2]
            last_tick = record[5]
            count += 1
            for i, v in enumerate(record[-3:]):
                totals[i] += v
            if stream:
                writer.writerow(record)
    finally:
        if stream:
            stream.close()
    assert count == WORK[name][1]
    row = dict(
        workload=name,
        mode=mode,
        calls=count,
        references=len(ev["same_outputs"]),
        ret_to_gate=totals[0],
        gate_ret=totals[1],
        roi_cycles=totals[2],
        first_call_to_exit=(tick - first_tick) // PERIOD,
        last_resume_to_exit=(tick - last_tick) // PERIOD,
        whole_cycles=fields["system.cpu.numCycles"],
        exit_tick=tick,
        sim_insts=fields["simInsts"],
        injected_save=0,
        injected_load=0,
        retired_save=0,
        retired_load=0,
        policy_records=sum(events.values()),
        reserved=events["reserve"],
        charged=events["charge"],
        roi_delta_vs_dec11=totals[2] - ev["row"]["roi_cycles"],
    )
    if emit:
        save(
            path / "evidence.json",
            dict(
                row=row,
                policy_events=events,
                source=str(ref),
                outputs=ev["same_outputs"],
            ),
        )
    return row


def compare(batch, rows, emit=False):
    assert len(rows) == 9 and sum(x["references"] for x in rows) == 21
    for name, (_, n) in WORK.items():
        group = [x for x in rows if x["workload"] == name]
        assert {r["mode"] for r in group} == set(POLICIES)
        for field in (
            "ret_to_gate",
            "gate_ret",
            "roi_cycles",
            "first_call_to_exit",
            "last_resume_to_exit",
            "whole_cycles",
            "exit_tick",
            "sim_insts",
        ):
            assert len({r[field] for r in group}) == 1, (name, field)

        def records(mode):
            with gzip.open(batch / mode / name / "windows.csv.gz", "rt") as f:
                yield from f

        count = 0
        for line in zip(*(records(m) for m in POLICIES), strict=True):
            assert len(set(line)) == 1, (name, count, line)
            count += 1
        assert count == n + 1
        print("identical windows", name, n, "ROI sum", group[0]["roi_cycles"])
    if emit:
        with (batch / "summary.csv").open("x", newline="") as out:
            report = csv.DictWriter(
                out, fieldnames=rows[0], lineterminator="\n"
            )
            report.writeheader()
            report.writerows(
                sorted(rows, key=lambda r: (r["workload"], r["mode"]))
            )
    print(
        "PASS: 9 controls, 21 outputs, 242136 matched call triplets, "
        "zero injected or retired prefixes."
    )


def replay_history():
    for name, (source, calls) in WORK.items():
        ref, ev, targets, *_ = protocol(name)
        n = 0
        total = 0
        with gzip.open(ref / "windows.csv.gz", "rt") as stream:
            archived = csv.reader(stream)
            assert tuple(next(archived)) == WINDOW_KEYS
            for row, orig in zip(
                windows(ref / "m5out/retire.gz", targets),
                archived,
                strict=True,
            ):
                assert list(map(str, row)) == orig
                n += 1
                total += row[-1]
        assert n == calls and total == ev["row"]["roi_cycles"]
        print("historical replay", name, n, total)


def main():
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions")
    command = sys.argv[1]
    preflight()
    if command == "preflight":
        return
    if command == "history":
        replay_history()
        return
    batch = Path(sys.argv[2]).resolve()
    if command == "verify":
        rows = [
            verify(batch / m / name, name, m)
            for name in WORK
            for m in POLICIES
        ]
        compare(batch, rows)
        return
    assert command == "run" and BINARY.is_file() and batch.parent == HERE
    for mode in POLICIES:
        (batch / mode).mkdir()
    rows = []
    failures = []
    with ThreadPoolExecutor(
        int(os.environ.get("XK_CONTROL_JOBS", "9"))
    ) as pool:
        jobs = {
            pool.submit(launch, batch, name, m): (name, m)
            for name in WORK
            for m in POLICIES
        }
        for f in as_completed(jobs):
            try:
                rows.append(f.result())
            except Exception:
                failures.append(jobs[f])
                traceback.print_exc()
    if failures:
        raise RuntimeError(f"Failed controls: {failures}")
    compare(batch, rows, emit=True)


if __name__ == "__main__":
    main()
