# SPDX-License-Identifier: BSD-3-Clause
"""Run one frozen Foreman ROI, warming all policies from process start."""

import argparse
import csv
import filecmp
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from elftools.elf.elffile import ELFFile

HERE = Path(__file__).resolve().parent
REPO = next(
    path for path in HERE.parents if (path / "src/cpu/o3/cpu.cc").is_file()
)
sys.path.insert(0, str(REPO / "tests/test-progs/spec"))
from run import prepare_workdir

MODES = ("sw", "off", "immediate", "auto", "per-function")
NAMES = ("setup", "chroma")
OUTPUTS = ("heldout-meta.txt", "heldout-output.bin")


def write_json(path, obj):
    path.write_text(json.dumps(obj, indent=2) + "\n")


def symbols(elf, mode):
    required = ["heldout_mb_boundary"]
    if mode == "ref":
        required.extend(("SetupFastFullPelSearch", "official_chroma"))
    elif mode == "plain":
        required.extend(("b_SetupFastFullPelSearch", "b_chroma"))
    else:
        required.extend(("b_SetupFastFullPelSearch", "b_chroma"))
        for f in NAMES:
            required.extend((f"__{f}_text_lo", f"__{f}_text_hi"))
            points = ["gate", "dasicscall", "return_gate", "gate_ret"]
            if mode != "sw":
                points.extend(
                    ("proreg_g", "proreg_f", "clr_g", "clr_f", "leave")
                )
            if mode not in ("sw", "off"):
                points.append("regloan_cfg")
            required.extend(f"{f}_{point}" for point in points)
    with elf.open("rb") as stream:
        table = ELFFile(stream).get_section_by_name(".symtab")

        def address(name):
            matches = {
                int(sym["st_value"])
                for sym in table.get_symbol_by_name(name) or ()
                if sym["st_shndx"] != "SHN_UNDEF"
            }
            if len(matches) != 1:
                raise ValueError(
                    f"Missing or ambiguous {name} in {elf}: {matches}"
                )
            return matches.pop()

        return {name: address(name) for name in required}


def file_identity(path):
    info = path.stat()
    return [str(path), info.st_size, info.st_mtime_ns]


def launch(batch, mode):
    app = (
        Path(
            os.environ.get("V5_SPEC_ROOT", REPO / "tests/test-progs/spec")
        ).resolve()
        / "riscv-h264ref"
    )
    invocations = json.loads((app / "workload.json").read_text())["sizes"][
        "test"
    ]["runs"]
    if len(invocations) != 1 or invocations[0]["argv"] != [
        "-d",
        "foreman_test_encoder_baseline.cfg",
    ]:
        raise ValueError("Unexpected Foreman input")
    args = invocations[0]["argv"]
    emulated = mode in ("ref", "plain")
    case = batch / ("reference" if mode == "ref" else mode)
    work = case / "work"
    elf = batch / "guest" / f"{mode}.elf"
    syms = symbols(elf, mode)
    if emulated:
        lib = batch / "heldout-qemu.so"
        names = [
            "heldout_mb_boundary",
            *(
                ("SetupFastFullPelSearch", "official_chroma")
                if mode == "ref"
                else ("b_SetupFastFullPelSearch", "b_chroma")
            ),
        ]
        params = [
            f"{key}={syms[name]:#x}"
            for key, name in zip(("boundary", "setup", "chroma"), names)
        ]
        if "," in str(lib):
            raise ValueError("QEMU requires a batch path without a comma")
        cmd = [
            "qemu-riscv64",
            "-d",
            "plugin",
            "-D",
            str(case / "qemu-events.csv"),
            "-plugin",
            ",".join([str(lib), *params]),
            str(elf),
            *args,
        ]
        identity = [file_identity(elf), file_identity(lib)]
    else:
        sim = REPO / "build/RISCV_DASICS/gem5.opt"
        cmd = [
            str(sim),
            "--listener-mode=off",
            f"--outdir={case/'m5out'}",
            str(HERE / "heldout-config.py"),
            "--workdir",
            str(work),
            "--stdout",
            str(work / "stdout"),
            "--stderr",
            str(work / "stderr"),
            str(elf),
            *args,
        ]
        identity = [
            file_identity(p)
            for p in (
                elf,
                sim,
                batch / "heldout-observer.so",
                HERE / "heldout-config.py",
            )
        ]
    manifest = {"assets": identity, "command": cmd, "mode": mode}
    status = case / "exit-code"
    if status.is_file() and status.read_text().strip() == "0":
        if json.loads((case / "manifest.json").read_text()) != manifest:
            raise RuntimeError(
                f"{case}: completed run uses different executable or settings"
            )
        if all(
            (work / o).is_file() and (work / o).stat().st_size for o in OUTPUTS
        ):
            print(f"{mode}: using completed run", flush=True)
            return
    if case.exists():
        raise FileExistsError(
            f"{case}: incomplete run; examine it and move it aside before retrying"
        )
    prepare_workdir(app, "test", work, None)
    write_json(case / "markers.json", syms)
    write_json(case / "manifest.json", manifest)
    write_json(case / "command.json", cmd)
    env = os.environ | {
        "LC_ALL": "C",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "HELDOUT_CASE": str(case),
        "GEM5_REPO_DIR": str(REPO),
    }
    log = case / ("qemu.log" if emulated else "gem5.log")
    with log.open("w") as f:
        result = subprocess.run(
            cmd, cwd=work, env=env, stdout=f, stderr=subprocess.STDOUT
        )
    status.write_text(f"{result.returncode}\n")
    result.check_returncode()
    for name in OUTPUTS:
        if not (work / name).is_file() or not (work / name).stat().st_size:
            raise ValueError(f"{case}: absent or empty {name}")
    print(f"{mode}: guest exited successfully", flush=True)


def held_visits(path):
    text = path.read_text()

    def val(key):
        m = re.findall(rf"^{key}\s*[=:]?\s*(\d+)\s*$", text, re.M)
        if len(m) != 1:
            raise ValueError(f"{path}: invalid {key}")
        return int(m[0])

    return val("begin_visit"), val("end_visit")


def check_reference(batch):
    reference = batch / "reference"
    plain = batch / "plain"
    for file in OUTPUTS:
        if not filecmp.cmp(
            reference / "work" / file, plain / "work" / file, shallow=False
        ):
            raise ValueError(
                f"The ordinary Foreman and isolated bodies disagree on {file}"
            )
    begin, end = held_visits(reference / "work" / OUTPUTS[0])
    if (begin, end) != (199, 206):
        raise ValueError(f"Unexpected macroblock visits {begin}, {end}")
    gold = None
    for case in (reference, plain):
        seen = 0
        calls = []
        for ln in (case / "qemu-events.csv").read_text().splitlines():
            m = re.fullmatch(r"(\d+),(boundary|setup|chroma)", ln)
            if not m:
                raise ValueError(f"{case}: malformed QEMU event {ln!r}")
            visit, kind = int(m[1]), m[2]
            if kind == "boundary":
                seen += 1
            if visit != seen:
                raise ValueError(f"{case}: incorrect visit at {ln!r}")
            if kind != "boundary" and begin <= seen < end:
                calls.append((seen, kind))
        if seen != end or {r[1] for r in calls} != set(NAMES):
            raise ValueError(
                f"{case}: incomplete reference prefix or missing function"
            )
        with (case / "qemu-roi.csv").open("w", newline="") as file:
            w = csv.writer(file, lineterminator="\n")
            w.writerow(("visit", "function"))
            w.writerows(calls)
        if gold is None:
            gold = calls
        elif gold != calls:
            raise ValueError("Ordinary and isolated QEMU call streams differ")
    write_json(
        batch / "roi-boundaries.json",
        {
            "begin_visit": begin,
            "end_visit": end,
            "frame": 2,
            "first_mb": 0,
            "next_mb": 7,
        },
    )
    print(
        f"QEMU ROI {begin}..{end}; setup={sum(name=='setup' for _,name in gold)}, chroma={sum(name=='chroma' for _,name in gold)}",
        flush=True,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("batch", type=Path)
    p.add_argument("mode", choices=("ref", "plain", "check-reference", *MODES))
    a = p.parse_args()
    if a.mode == "check-reference":
        check_reference(a.batch.resolve())
    else:
        launch(a.batch.resolve(), a.mode)
