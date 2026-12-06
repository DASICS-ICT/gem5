# SPDX-License-Identifier: BSD-3-Clause
"""Pair compiled SPEC calls, retaining the original input and real caller."""

import configparser
import csv
import json
import os
import re
import subprocess
import sys
from bisect import bisect_right
from collections import Counter
from pathlib import Path

d = Path(sys.argv[1]).resolve()
batch = d.parent
is_dct = d.name == "h264-dct"
body = "b_h264_dct" if is_dct else "b_h264_dist"
checks = f'protected-{d.name.removeprefix("h264-")}-checks.csv'
repo = next(
    p for p in batch.parents if (p / "configs/spec/spec_platform.py").is_file()
)
ordinary = (
    Path(
        os.environ.get("V5_SPEC_ROOT", repo / "tests/test-progs/spec")
    ).resolve()
    / "riscv-h264ref"
)
sys.path.insert(0, str(repo / "tests/test-progs/spec"))
import run as spec

n = 256 if is_dct else 1
v = sys.argv[2]
elf = d / "guest" / f"{v if v in ('ref','plain','sw') else 'hw'}.elf"
dst = d / v
dst.mkdir(exist_ok=False)
work = dst / "work"
spec.prepare_workdir(ordinary, "test", work, None)
argv = json.loads((ordinary / "workload.json").read_text())["sizes"]["test"][
    "runs"
][0]["argv"]


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def symbols():
    tab = subprocess.check_output(
        ["riscv64-linux-gnu-nm", "-n", str(elf)], text=True
    )
    return {
        l.split()[2]: int(l.split()[0], 16)
        for l in tab.splitlines()
        if len(l.split()) == 3
    }


if v in ("ref", "plain"):
    with (dst / "qemu.log").open("w") as f:
        subprocess.run(
            ["qemu-riscv64", str(elf), *argv],
            cwd=work,
            stdout=f,
            stderr=subprocess.STDOUT,
            check=True,
            timeout=150,
        )
    assert len((work / checks).read_text().splitlines()) == n
    print(v, len(checks))
    sys.exit()
sym = symbols()
callout = subprocess.check_output(
    [
        "riscv64-linux-gnu-objdump",
        "-d",
        "--disassemble="
        + ("__wrap_dct_luma_16x16" if is_dct else "h264_wrapper"),
        str(elf),
    ],
    text=True,
)
call = re.search(
    r"^\s*([0-9a-f]+):\s+(\w+)\s+jal\s+\w+ <h264_gate>", callout, re.M
)
assert call
start = int(call[1], 16)
end = start + len(call[2]) // 2
points = {"start": start, "end": end}
points.update(
    {k: sym[k] for k in [body, "gate_call", "gate_return", "gate_ret"]}
)
if is_dct:
    points.update({k: sym[k] for k in ("b_h264_sign", "b_h264_fail")})
m = dst / "m5out"
env = os.environ.copy()
env["REAL_PRF_BORROW"] = str(int(v == "on"))
env["REAL_PRF_INT"] = "128"
env["REAL_PRF_FP"] = "160"
cmd = [
    str(repo / "build/RISCV_DASICS/gem5.opt"),
    "--listener-mode=off",
    f"--outdir={m}",
    "--debug-flags=PcCountTracker",
    "--debug-file=retire.log",
    str(batch / "pressure_config.py"),
    "--workdir",
    str(work),
    "--stdout",
    str(work / "out"),
    "--stderr",
    str(work / "err"),
]
for name, pc in points.items():
    cmd.extend(("--retired-pc", f"{name}={pc:#x}"))
cmd.extend([str(elf), *argv])
write_json(dst / "command.json", cmd)
with (dst / "gem5.log").open("w") as f:
    sub = subprocess.run(
        cmd,
        cwd=work,
        stdout=f,
        stderr=subprocess.STDOUT,
        env=env,
        timeout=700 if is_dct else 2200,
    )
assert (
    sub.returncode == 0
    and "Guest exit code: 0" in (dst / "gem5.log").read_text()
)
assert (work / checks).read_bytes() == (d / "ref/work" / checks).read_bytes()
cfg = configparser.ConfigParser(interpolation=None)
cfg.read(m / "config.ini")
cpu = cfg["system.cpu"]
assert tuple(
    cpu.getint(k)
    for k in ["numROBEntries", "numPhysIntRegs", "numPhysFloatRegs"]
) == (96, 128, 160)
assert cpu.getboolean("dasicsSaveProbe") == (v == "on")
seen = Counter()
intervals = []
open_tick = None
with (m / "retire.log").open() as f:
    for line in f:
        ev = re.match(r"^\s*(\d+):.*?retired pc=(0x[0-9a-f]+)", line)
        if not ev:
            continue
        tick, pc = int(ev[1]), int(ev[2], 16)
        seen[pc] += 1
        if pc == start:
            assert open_tick is None
            open_tick = tick
        if pc == end:
            assert open_tick is not None and (tick - open_tick) % 500 == 0
            intervals.append((open_tick, tick, (tick - open_tick) // 500))
            open_tick = None
assert len(intervals) == n and seen[points[body]] == n
if is_dct:
    assert not seen[points["b_h264_fail"]]
for k in ("gate_call", "gate_return", "gate_ret"):
    assert seen[points[k]] == n
with (dst / "windows.csv").open("w") as f:
    wr = csv.writer(f)
    wr.writerow(("occurrence", "start_tick", "end_tick", "cycles"))
    wr.writerows((i, *x) for i, x in enumerate(intervals, 1))
data = {
    "calls": n,
    "sum": sum(x[2] for x in intervals),
    "mean": sum(x[2] for x in intervals) / n,
    "guest_digest_matches": True,
    "owner_sites": {},
    "prefixes": {},
}
if is_dct:
    data["sign_calls"] = seen[points["b_h264_sign"]]
read = lambda p: list(csv.DictReader(p.open()))
pre = read(m / "prefix-events.csv")
assert json.loads((m / "prefix-checkpoints.json").read_text())[-1][
    "events"
] == len(pre)
rsv = {
    int(p["owner"]): p
    for p in pre
    if p["stage"] == "retire" and p["kind"] == "SAVE"
}
data["prefixes"] = dict(
    Counter((p["kind"] + "_" + p["stage"] + "_" + p["bank"]) for p in pre)
)
owners = read(m / "borrower-retire.csv")
sites = Counter()
hit_calls = set()
for p in owners:
    tick = int(p["tick"])
    no = int(p["sn"])
    pc = int(p["pc"], 16)
    assert (
        no in rsv and rsv[no]["pc"] == p["pc"] and int(rsv[no]["tick"]) <= tick
    )
    if sym["__dasics_untrusted_start"] <= pc < sym["__dasics_untrusted_end"]:
        i = bisect_right([val[0] for val in intervals], tick) - 1
        assert 0 <= i < n and tick <= intervals[i][1]
        hit_calls.add(i + 1)
        sites[p["pc"]] += 1
data.update(
    owner_sites=dict(sites),
    calls_with_body_borrow=sorted(hit_calls),
    body_borrowers=sum(sites.values()),
    total_retired_borrowers=len(owners),
    whole=int(
        re.search(
            r"^system\.cpu\.numCycles\s+(\d+)",
            (m / "stats.txt").read_text(),
            re.M,
        )[1]
    ),
)
write_json(dst / "result.json", data)
print(v, data)
