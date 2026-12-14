# SPDX-License-Identifier: BSD-3-Clause
"""Read-only parity check for chroma before and after IQ/FU instrumentation.

Run with python3 -B verify_parity.py.  --self-test uses the previous batch
on both sides to test the parser and does not claim instrumented parity.
Only the measured traces are read.  Output is a concise text report.
"""

import argparse
import configparser
import csv
import hashlib
import json
import re
from collections import (
    Counter,
    defaultdict,
)
from pathlib import Path

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "20261213-capture-x-k-01" / "primary"
VARIANTS = {
    "C12": (19541500, 459685, 510, 512),
    "C13": (19556664, 472036, 765, 768),
}
FOCUS = (306, 1229, 1240, 1243, 1244, 1256, 1257, 1296, 1298, 1308, 1319, 1883)
HOST_STATS = {
    "hostSeconds",
    "hostTickRate",
    "hostMemory",
    "hostInstRate",
    "hostOpRate",
}
PERIOD = 500
BODY, END = 0xB7430, 0xB76E8
TRACES = (
    "windows.csv",
    "xk.csv",
    "m5out/committed.csv",
    "m5out/path.csv",
    "m5out/timeline.csv",
)


def rows(path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream)


def same_content(left, right):
    """Compare blocks directly; the digest identifies the checked contents."""
    digest = hashlib.sha256()
    size = 0
    with left.open("rb") as a, right.open("rb") as b:
        while True:
            x, y = a.read(1024 * 1024), b.read(1024 * 1024)
            if x != y:
                diff = next(
                    (i for i, pq in enumerate(zip(x, y)) if pq[0] != pq[1]),
                    min(len(x), len(y)),
                )
                raise ValueError(
                    f"{left} and {right} differ at byte {size + diff}"
                )
            if not x:
                break
            size += len(x)
            digest.update(x)
    assert size > 0, left
    return size, digest.hexdigest()


def check_mapping(a, b, label, allow_new=False):
    missing = sorted(a.keys() - b.keys())
    changed = sorted(k for k in a.keys() & b.keys() if a[k] != b[k])
    new = sorted(b.keys() - a.keys())
    if missing or changed or (new and not allow_new):
        samples = [(k, a[k], b[k]) for k in changed[:4]]
        raise ValueError(
            f"{label}: missing={missing[:8]} changed={samples} added={new[:8]}"
        )
    return len(new)


def stats(case):
    fields = {}
    starts = ends = 0
    for line in (case / "m5out/stats.txt").read_text().splitlines():
        if line.startswith("----------"):
            starts += int("Begin Simulation" in line)
            ends += int("End Simulation" in line)
            continue
        parts = line.partition("#")[0].split()
        if not parts or parts[0] in HOST_STATS:
            continue
        name, *values = parts
        assert name not in fields and values, (case, name)
        fields[name] = tuple(values)
    assert starts == ends == 1
    return fields


def protocol(case, version):
    read = lambda name: json.loads((case / name).read_text())
    m, result, cmd = (
        read("manifest.json"),
        read("verified.json"),
        read("command.json"),
    )
    assert (case / "exit-code").read_text().strip() == "0"
    assert m["workload"] == result["workload"] == "chroma"
    assert m["version"] == result["version"] == version
    assert m["mode"] == result["mode"] == "immediate"
    assert m["calls"] == result["calls"] == 256
    assert m["body_range"] == [BODY, END] and m["markers"]["body"] == BODY
    assert m["guest_policy"] == result["guest_policy"]
    env = {k: m["xk_env"][k] for k in ("XK_RELEASE", "XK_X", "XK_K")}
    assert env == {"XK_RELEASE": "capture", "XK_X": "1", "XK_K": version[-1]}
    assert m["xk_env"] == result["xk_env"]
    with (case / "xk.csv").open() as stream:
        assert stream.readline().strip() == (
            f"# release=capture x=1 k={version[-1]} enabled=1"
        )
    assert cmd[cmd.index("--workdir") + 1] == m["guest_cwd"]
    assert cmd[-len(m["argv"]) - 1 :] == [m["executable"], *m["argv"]]
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.optionxform = str
    with (case / "m5out/config.ini").open() as src:
        cfg.read_file(src)
    work, cpu = cfg["system.cpu.workload"], cfg["system.cpu"]
    assert work["cmd"].split() == [m["argv0"], *m["argv"]]
    assert work["cwd"] == m["guest_cwd"]
    assert Path(work["executable"]).samefile(m["executable"])
    assert work["env"] == "LC_ALL=C OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1"
    redirect = cfg[cfg["system"]["redirect_paths"]]
    assert redirect["app_path"].rstrip("/") == m["guest_cwd"]
    assert Path(redirect["host_paths"]).samefile(case / "work")
    for key, fname in (("output", "stdout"), ("errout", "stderr")):
        assert Path(work[key]).resolve() == (case / "work" / fname).resolve()
    assert cfg["system.workload"].getboolean("dasics_init")
    assert cfg[cpu["clk_domain"]].getint("clock") == PERIOD
    assert (
        cpu.getboolean("dasicsSaveProbe")
        and cpu["dasicsMaxPendingBorrows"] == "0 0"
    )
    core = (
        "numThreads",
        "numROBEntries",
        "numPhysIntRegs",
        "numPhysFloatRegs",
        "LQEntries",
        "SQEntries",
        "dasicsNumBorrowCandidates",
    )
    assert [cpu.getint(k) for k in core] == [1, 96, 128, 160, 56, 32, 31]
    exclude = {
        ("system.cpu.workload", key)
        for key in ("executable", "output", "errout")
    } | {(redirect.name, "host_paths")}
    conf = {
        (s, k): v
        for s in cfg.sections()
        for k, v in cfg[s].items()
        if (s, k) not in exclude
    }
    exit_ticks = re.findall(
        r"^Exiting @ tick (\d+) because exiting with last active thread context\. Guest exit code: 0$",
        (case / "gem5.log").read_text(),
        re.M,
    )
    assert exit_ticks == [str(result["exit_tick"])]
    assert len(m["output_references"]) == result["qemu_matches"] == 1
    for name, src in m["input_files"].items():
        assert (case / "work" / name).samefile(src), name
    for name, ref in m["output_references"].items():
        output = case / "work" / name
        assert not output.samefile(ref)
        same_content(output, Path(ref))
    guest = {
        k: m[k]
        for k in (
            "argv0",
            "argv",
            "guest_cwd",
            "markers",
            "body_range",
            "calls",
            "frame",
            "mode",
            "guest_policy",
            "version",
        )
    }
    guest.update(env)
    summary = {k: v for k, v in result.items() if k != "xk_env"}
    return m, guest, conf, summary


def endpoint(case, m, summary):
    markers = defaultdict(list)
    counts = Counter()
    for r in rows(case / "m5out/committed.csv"):
        counts[r["kind"]] += 1
        if r["kind"] == "marker":
            assert m["markers"][r["label"]] == int(r["pc"], 16)
            markers[r["label"]].append((int(r["sn"]), int(r["tick"])))
    assert set(markers) == set(m["markers"])
    assert all(len(v) == 256 for v in markers.values())
    assert counts["borrower"] == summary["retired_borrower"]
    assert counts["SAVE"] == summary["retired_save"]
    assert counts["LOAD"] == summary["retired_load"]
    windows = list(rows(case / "windows.csv"))
    assert len(windows) == 256
    gate = prev = 0
    for j, r in enumerate(windows):
        start, end = int(r["start_tick"]), int(r["end_tick"])
        assert j + 1 == int(r["call"])
        assert start == markers["start"][j][1] and end == markers["end"][j][1]
        assert (
            prev
            <= start
            <= markers["body"][j][1]
            <= markers["return_gate"][j][1]
            <= end
        )
        assert (end - start) == int(r["window_cycles"]) * PERIOD
        gate += int(r["window_cycles"])
        prev = end
    first = markers["start"][0][1]
    assert (
        first == summary["first_gate_tick"]
        and prev == summary["final_return_tick"]
    )
    roi = summary["full_cycles"]
    assert roi * PERIOD == summary["exit_tick"] - first
    assert (
        gate == summary["window_cycles"]
        and roi - gate == summary["outside_windows_cycles"]
    )
    assert (roi, gate, counts["SAVE"], counts["LOAD"]) == VARIANTS[
        m["version"]
    ]
    print(
        f"calls=256 ROI={roi} gate={gate} outside={roi-gate} "
        f"SAVE={counts['SAVE']} LOAD={counts['LOAD']}"
    )
    return markers


def inspect_body(case, markers):
    # Exact byte equality has already established trace parity per policy.
    # Reconstruct retirement order independently from markers and ordinal.
    stages = {"R": {}, "W": {}}
    for r in rows(case / "m5out/timeline.csv"):
        pc = int(r["pc"], 16)
        if not BODY <= pc < END:
            continue
        sn = int(r["sn"])
        visits = stages[r["stage"]]
        assert sn not in visits, sn
        visits[sn] = (pc, int(r["tick"]))
    rename, wb = stages["R"], stages["W"]
    path = hashlib.sha256()
    guest_count = writers = call = 0
    inside = False
    focus = {}
    start = dict(markers["body"])
    ret = dict(markers["return_gate"])
    for r in rows(case / "m5out/path.csv"):
        if r["kind"] in ("S", "L"):
            continue
        sn = int(r["sn"])
        if sn in start:
            assert not inside
            inside = True
            origin = start[sn]
            call += 1
            index = 0
            ordinal = int(r["ordinal"])
        if sn in ret:
            assert (
                inside
                and index == 1884
                and int(r["ordinal"]) == ordinal + index
            )
            assert int(r["tick"]) == ret[sn]
            inside = False
            continue
        if not inside:
            continue
        pc = int(r["pc"], 16)
        assert BODY <= pc < END and int(r["ordinal"]) == ordinal + index
        assert int(r["tick"]) >= origin
        rn, issue, commit = (int(r[k]) for k in ("rename", "issue", "tick"))
        assert rename[sn] == (pc, rn) and rn <= issue <= commit
        assert bool(r["dst"].strip()) == (sn in wb)
        times = [rn, issue, None, commit]
        if sn in wb:
            writers += 1
            dest, result = wb[sn]
            assert dest == pc and issue <= result <= commit
            times[2] = result
        assert all(t is None or not t % PERIOD for t in times)
        # Compare only retired guest identity across K. SNs, allocations and
        # timestamps need equality within each original/replay pair, not across K.
        path.update(f"{call},{index},{pc},{r['upc']},{r['op']}\n".encode())
        if call == 4 and index in FOCUS:
            regs = lambda s: "+".join(r[s].split()) or "-"
            rel = [
                "-" if t is None else str((t - origin) // PERIOD)
                for t in times
            ]
            focus[index] = (
                sn,
                r["pc"],
                r["op"],
                regs("src"),
                regs("dst"),
                *rel,
                r["save"],
            )
        guest_count += 1
        index += 1
    assert not inside and call == 256 and guest_count == 256 * 1884
    assert len(focus) == len(FOCUS) and writers == 438784
    for source, target in ((1243, 1244), (1256, 1257)):
        assert focus[source][4] in focus[target][3].split("+")
    print(
        f"guest_instructions={guest_count} writers={writers} guest_path_sha256={path.hexdigest()}"
    )
    print(
        "Call 4, body-relative cycles: offset SN PC op sources dest rename issue WB retire SAVE_SN"
    )
    for index in FOCUS:
        print(index, *focus[index])
    return path.digest()


def verify(old, new, version):
    print(f"Checking {version}", flush=True)
    ma, ga, ca, va = protocol(old, version)
    mb, gb, cb, vb = protocol(new, version)
    check_mapping(ga, gb, "guest")
    check_mapping(va, vb, "verified endpoints")
    extra_cfg = check_mapping(
        ca, cb, "simulator configuration", allow_new=True
    )
    sa, sb = stats(old), stats(new)
    extra_stats = check_mapping(sa, sb, "simulated statistics", allow_new=True)
    assert sb["finalTick"] == (str(vb["exit_tick"]),)
    print(
        f"matched_config_fields={len(ca)} additional_fields={extra_cfg} "
        f"matched_nonhost_stats={len(sa)} additional_stats={extra_stats}"
    )
    size, digest = same_content(Path(ma["executable"]), Path(mb["executable"]))
    print(f"guest_elf: {size} bytes sha256={digest}")
    for key in ("input_files", "output_references"):
        assert ma[key].keys() == mb[key].keys()
        for name, src in ma[key].items():
            same_content(Path(src), Path(mb[key][name]))
    print(
        f"matched_guest_inputs={len(ma['input_files'])} QEMU_output_checks=1_per_case"
    )
    for filename in TRACES:
        size, digest = same_content(old / filename, new / filename)
        print(f"byte_equal {filename}: {size} bytes sha256={digest}")
    markers = endpoint(new, mb, vb)
    return inspect_body(new, markers)


def main():
    if not __debug__:
        raise RuntimeError("Python assertions must be enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    local = PREVIOUS if args.self_test else HERE / "primary"
    print("Baseline:", PREVIOUS)
    print("Candidate:", local)
    paths = []
    for version in VARIANTS:
        suffix = Path(version) / "chroma"
        paths.append(verify(PREVIOUS / suffix, local / suffix, version))
    assert paths[0] == paths[1], "C12 and C13 retired guest sequences diverged"
    if args.self_test:
        print(
            "SELF-TEST PASSED, source data only. No instrumented run was checked."
        )
    else:
        print(
            "PARITY PASSED for C12 and C13, including all 256 x 1884 retired guest paths."
        )


if __name__ == "__main__":
    main()
