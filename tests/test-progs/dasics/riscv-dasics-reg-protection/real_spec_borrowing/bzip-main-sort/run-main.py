# SPDX-License-Identifier: BSD-3-Clause
import configparser
import csv
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from elftools.elf.elffile import ELFFile

here = Path(__file__).resolve().parent
repo = next(
    p for p in here.parents if (p / "configs/spec/spec_platform.py").exists()
)
case = (
    Path(os.environ.get("V5_SPEC_ROOT", repo / "tests/test-progs/spec"))
    / "riscv-bzip2"
)
mode = sys.argv[1]
dataset = sys.argv[2] if len(sys.argv) > 2 else "program"
filename, size, subset = {
    "program": ("input.program", "5", "all"),
    "dryer": ("dryer.jpg", "2", "test"),
}[dataset]
result_root = here if dataset == "program" else here / "dryer"
elf = here / "build" / ("sw.elf" if mode == "sw" else "hw.elf")
with elf.open("rb") as f:
    sym = ELFFile(f).get_section_by_name(".symtab")

    def addr(k):
        return sym.get_symbol_by_name(k)[0]["st_value"]

    pcs = {
        k: addr(k)
        for k in [
            "sort_gate",
            "gate_call",
            "b_main_sort",
            "gate_return",
            "gate_ret",
            "sort_assert_fail",
        ]
    }
    lo, hi = addr("__dasics_untrusted_start"), addr("__dasics_untrusted_end")
    nmain = sym.get_symbol_by_name("b_main_sort")[0]["st_size"]
    rootpc = pcs["b_main_sort"]
    hot = rootpc + 0xBA
    code = next(
        sec
        for sec in sym.elffile.iter_sections()
        if sec["sh_addr"] <= hot < sec["sh_addr"] + sec["sh_size"]
        and sec["sh_flags"] & 4
    )
    pos = hot - code["sh_addr"]
    if code.data()[pos : pos + 2] != bytes.fromhex("6117"):
        raise ValueError("Expected the observed mainSort addi at offset 0xba")
    pcs["original_reject_instruction"] = hot
dest = result_root / "runs" / mode
dest.mkdir(parents=True, exist_ok=False)
work = dest / "work"
work.mkdir()
(work / filename).symlink_to(case / "data" / subset / "input" / filename)
out = dest / "m5out"
cmd = [
    str(repo / "build/RISCV_DASICS/gem5.opt"),
    "--listener-mode=off",
    f"--outdir={out}",
    "--debug-flags=PcCountTracker",
    "--debug-file=retire.log",
    str(here.parent / "pressure_config.py"),
    "--workdir",
    str(work),
    "--stdout",
    str(work / "stdout"),
    "--stderr",
    str(work / "stderr"),
]
for k, v in pcs.items():
    cmd += ["--retired-pc", f"{k}={v:#x}"]
cmd += [str(elf), filename, size]
env = os.environ | dict(
    REAL_PRF_BORROW="1" if mode == "on" else "0",
    REAL_PRF_INT="128",
    REAL_PRF_FP="160",
)
with (dest / "gem5.log").open("w") as log:
    rc = subprocess.run(
        cmd, stdout=log, stderr=subprocess.STDOUT, timeout=3300, env=env
    ).returncode
if rc != 0:
    raise RuntimeError(f"{mode} guest failed (rc={rc}), see {dest}/gem5.log")
cfg = configparser.ConfigParser(interpolation=None)
cfg.read(out / "config.ini")
cpu = cfg["system.cpu"]
assert (
    cpu.getint("numROBEntries"),
    cpu.getint("numPhysIntRegs"),
    cpu.getint("numPhysFloatRegs"),
) == (96, 128, 160)
assert cpu.getboolean("dasicsSaveProbe") == (mode == "on")
assert (
    "mainSort returned n=" in (work / "stdout").read_text()
    and "Guest exit code: 0" in (dest / "gem5.log").read_text()
)
from collections import Counter

ticks = {}
hits = Counter()
with (out / "retire.log").open() as f:
    pat = re.compile(r"^(\d+): .*?retired pc=(0x[0-9a-f]+)")
    for line in f:
        m = pat.search(line)
        if m:
            pc = int(m[2], 16)
            hits[pc] += 1
            if pc != hot:
                ticks[pc] = int(m[1])
for k in ("sort_gate", "gate_call", "b_main_sort", "gate_return", "gate_ret"):
    assert hits[pcs[k]] == 1, (k, hits[pcs[k]])
assert hits[hot] > 0 and hits[pcs["sort_assert_fail"]] == 0
with (out / "prefix-events.csv").open() as f:
    pr = list(csv.DictReader(f))
with (out / "borrower-retire.csv").open() as f:
    owners = list(csv.DictReader(f))
saves = {
    r["owner"]: r for r in pr if r["kind"] == "SAVE" and r["stage"] == "retire"
}
assert all(
    (r["pc"], r["bank"]) == (saves[r["sn"]]["pc"], saves[r["sn"]]["bank"])
    for r in owners
)
inside = [r for r in owners if lo <= int(r["pc"], 0) < hi]
exact = [r for r in inside if rootpc <= int(r["pc"], 0) < rootpc + nmain]
t = {
    k: ticks[v]
    for k, v in pcs.items()
    if k not in ("original_reject_instruction", "sort_assert_fail")
}
cycles = lambda a, b: (t[b] - t[a]) // 500
res = dict(
    mode=mode,
    stats=t,
    gate_cycles=cycles("sort_gate", "gate_ret"),
    body_cycles=cycles("b_main_sort", "gate_return"),
    original_reject_pc=hex(hot),
    ordinary_reject_pc="0x116d6",
    hotretire=hits[hot],
    injected_SAVE=sum(
        r["kind"] == "SAVE" and r["stage"] == "inject" for r in pr
    ),
    committed_SAVE=len(saves),
    committed_LOAD=sum(
        r["kind"] == "LOAD" and r["stage"] == "retire" for r in pr
    ),
    body_borrowers=len(inside),
    main_sort_borrowers=len(exact),
    real_borrower_pcs=Counter(r["pc"] for r in inside),
    checksums={
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in work.glob("*.bin")
    },
)
assert len(res["checksums"]) == 5
(dest / "raw-summary.json").write_text(json.dumps(res, indent=2))
print(json.dumps(res, indent=2))
