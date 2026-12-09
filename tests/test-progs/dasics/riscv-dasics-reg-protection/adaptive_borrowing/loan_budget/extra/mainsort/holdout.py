# SPDX-License-Identifier: BSD-3-Clause
"""Measure or replay six per-call quotas on the first train byoudoin mainSort."""

import argparse
import concurrent.futures
import configparser
import csv
import filecmp
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from capture_reference import (
    FILENAME,
    REGIONS,
    SIZE,
    official_input,
    verify_reference,
)
from elftools.elf.elffile import ELFFile

HERE = Path(__file__).resolve().parent
SUITE = HERE.parents[3]
REPO = SUITE.parents[3]
sys.path.insert(0, str(HERE.parent / "common"))
from check import (
    MODES,
    fail,
    inspect,
)

# These guest-visible strings affect the initial stack. Keep them independent
# of the physical dependency directories and fresh simulator output directory.
ARGV0 = Path("20261209-extra-functions-loan-budget-01/mainsort/guest/hw.elf")
CWD = Path("20261210-bzip2-byoudoin-budget-01/guest-cwd")


def read(path):
    return json.loads(path.read_text())


def save(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def clock():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def profile(path):
    cfg = configparser.ConfigParser(interpolation=None)
    with path.open() as stream:
        cfg.read_file(stream)
    return {section: dict(cfg[section]) for section in cfg.sections()}


def check_model(case, base, argv0, cwd, work, elf):
    mode = case.name
    # Change only the explicitly controlled parameters of the measured
    # program/k0 profile. Compare every other section, key, and value.
    expected = {section: dict(values) for section, values in base.items()}
    system = expected["system"]
    system["children"] = " ".join(
        sorted([*system["children"].split(), "redirect_paths"])
    )
    system["redirect_paths"] = "system.redirect_paths"
    expected["system.redirect_paths"] = dict(
        type="RedirectPath",
        app_path=f"{cwd}/",
        host_paths=f"{work}/",
        eventq_index=system["eventq_index"],
    )
    expected["system.cpu"].update(
        dasicsintloanbudget=str(MODES[mode]),
        dasicssaveprobe=str(mode != "sw").lower(),
    )
    expected["system.cpu.workload"].update(
        cmd=f"{argv0} {FILENAME} {SIZE}",
        cwd=str(cwd),
        executable=str(elf),
        output=str(work / "stdout"),
        errout=str(work / "stderr"),
    )
    actual = profile(case / "m5out/config.ini")
    fail(
        actual.keys() == expected.keys(), f"{case}: machine components differ"
    )
    for section, values in expected.items():
        delta = [
            k
            for k in values.keys() | actual[section].keys()
            if actual[section].get(k) != values.get(k)
        ]
        fail(not delta, f"{case}: v5_full difference in {section}: {delta}")


def guest_symbols(guest):
    sw, hw = (read(guest / f"{gate}.markers.json") for gate in ("sw", "hw"))
    for name in (
        "loaded_sections",
        "frame",
        "b_lo",
        "b_hi",
        "enter",
        "body_end",
    ):
        fail(sw[name] == hw[name], f"Unequal ELF layout: {name}")
    for key, pc in sw["markers"].items():
        fail(hw["markers"][key] == pc, f"Unequal marker: {key}")
    cfg_pc = hw["markers"]["cfg"]
    with (guest / "hw.elf").open("rb") as stream:
        (at,) = ELFFile(stream).address_offsets(cfg_pc, 4)
        stream.seek(at)
        word = int.from_bytes(stream.read(4), "little")
    fail(
        word == 0x0F00700B and cfg_pc + 4 == hw["markers"]["proreg_g"],
        "Wrong G/F policy or PROREG placement",
    )
    fail((guest / "sw.elf").is_file(), "Missing software gate")
    return {"sw": sw, "hw": hw}


def gate(mode):
    return "sw" if mode == "sw" else "hw"


def check_case(case, symbols, ref, base, guest, runs, batch_at_launch):
    mode = case.name
    work = case / "work"
    launch_work = batch_at_launch / mode / "work"
    elf = guest / f"{gate(mode)}.elf"
    argv0, cwd = runs / ARGV0, runs / CWD
    manifest = read(case / "manifest.json")
    expected = dict(
        mode=mode,
        budget=MODES[mode],
        executable=str(elf),
        argv0=str(argv0),
        guest_cwd=str(cwd),
        host_cwd=str(launch_work),
        configured_word=None if mode == "sw" else "0x0f00700b",
    )
    fail(
        all(manifest[k] == v for k, v in expected.items()),
        f"{case}: wrong manifest",
    )
    check_model(case, base, argv0, cwd, launch_work, elf)
    fail(
        (case / "guest.exit").read_text().strip() == "0",
        f"{case}: gem5 failed",
    )
    call = ref["first_call"]
    end = (
        f"mainSort returned n={call['nblock']} verb={call['verbosity']} "
        f"budget={ref['algorithm_budget_out']}"
    )
    fail(
        (work / "stdout").read_text().splitlines().count(end) == 1
        and (work / "stderr").stat().st_size == 0,
        f"{case}: wrong natural return",
    )
    for name in REGIONS:
        path = name + ".bin"
        fail(
            filecmp.cmp(
                work / path, case.parent / "qemu/after" / path, shallow=False
            ),
            f"{case}: {name} differs from ordinary QEMU",
        )
    info = symbols[gate(mode)]
    result = inspect(case, mode, info, info["b_lo"], info["b_hi"])
    result["post_return_cycles"] = (
        result["gate_to_exit_cycles"] - result["window_cycles"]
    )
    result["qemu_objects_verified"] = len(REGIONS)
    return result


def run_one(case, model, extra, inp, symbols, ref, base):
    mode = case.name
    batch = case.parent
    work = case / "work"
    work.mkdir(parents=True)
    guest = extra / "mainsort/guest"
    elf = guest / f"{gate(mode)}.elf"
    runs = SUITE / "build/runs"
    argv0, cwd = runs / ARGV0, runs / CWD
    (case / "started_at").write_text(clock() + "\n")
    status = 1
    try:
        (work / FILENAME).symlink_to(inp)
        # SE resolves the host redirect before the guest opens an output.
        for name in REGIONS:
            (work / (name + ".bin")).touch()
        cmd = [
            str(model),
            "--listener-mode=off",
            f"--outdir={case / 'm5out'}",
            str(HERE / "holdout_config.py"),
            "--workdir",
            str(work),
            "--stdout",
            str(work / "stdout"),
            "--stderr",
            str(work / "stderr"),
            str(elf),
            FILENAME,
            SIZE,
        ]
        env = dict(
            os.environ,
            LC_ALL="C",
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            EXTRA_MODE=mode,
            DASICS_BUDGET=str(MODES[mode]),
            EXTRA_GUEST_SYMBOLS=str(guest / f"{gate(mode)}.markers.json"),
            GEM5_REPO_DIR=str(REPO),
            DASICS_BUDGET_EVENTS=str(case / "budget-events.csv"),
            HOLDOUT_COMMON=str(extra / "common"),
            HOLDOUT_HOST_CWD=str(work),
            HOLDOUT_GUEST_CWD=str(cwd),
            HOLDOUT_ARGV0=str(argv0),
        )
        save(
            case / "manifest.json",
            dict(
                mode=mode,
                budget=MODES[mode],
                executable=str(elf),
                argv0=str(argv0),
                guest_cwd=str(cwd),
                host_cwd=str(work),
                command=cmd,
                configured_word=None if mode == "sw" else "0x0f00700b",
            ),
        )
        print(clock(), "START", mode, flush=True)
        with (case / "gem5.log").open("wb") as log:
            proc = subprocess.run(
                cmd, cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT
            )
        (case / "guest.exit").write_text(str(proc.returncode) + "\n")
        proc.check_returncode()
        result = check_case(case, symbols, ref, base, guest, runs, batch)
        save(case / "validated.json", result)
        status = 0
        print(clock(), "PASS", mode, result["gate_to_exit_cycles"], flush=True)
        return result
    finally:
        (case / "exit-code").write_text(str(status) + "\n")
        (case / "finished_at").write_text(clock() + "\n")


def evaluate(data, reference, output):
    fail(
        len({v["gate_start_tick"] for k, v in data.items() if k != "sw"}) == 1,
        "Hardware groups diverged before entering the gate",
    )
    sw = data["sw"]["gate_to_exit_cycles"]
    k2 = data["k2"]["gate_to_exit_cycles"]
    other = {
        k: v["gate_to_exit_cycles"]
        for k, v in data.items()
        if k not in ("sw", "k2")
    }
    best_other = min(other.values())
    fields = [
        "mode",
        "budget",
        "window_cycles",
        "post_return_cycles",
        "gate_to_exit_cycles",
        "saved_vs_software",
        "cycles_minus_k2",
        "retired_save",
        "retired_borrower",
        "retired_load",
        "unmatched_retired_save",
        "outstanding_slots_without_load",
        "gate_start_tick",
        "exit_tick",
    ]
    with (output / "summary.csv").open("w", newline="") as stream:
        out = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        out.writeheader()
        for mode in MODES:
            row = data[mode] | dict(
                budget=MODES[mode],
                saved_vs_software=sw - data[mode]["gate_to_exit_cycles"],
                cycles_minus_k2=data[mode]["gate_to_exit_cycles"] - k2,
            )
            out.writerow({k: row[k] for k in fields})
    result = dict(
        input=FILENAME,
        size=SIZE,
        nblock=reference["first_call"]["nblock"],
        algorithm_budget_in=reference["algorithm_budget_in"],
        algorithm_budget_out=reference["algorithm_budget_out"],
        software_cycles=sw,
        k2_cycles=k2,
        k2_saved_vs_sw=sw - k2,
        k2_saved_vs_sw_percent=100 * (sw - k2) / sw,
        best_other_modes=[k for k, v in other.items() if v == best_other],
        best_other_cycles=best_other,
        k2_saved_vs_best_other=best_other - k2,
        k2_unique_hardware_winner=(k2 < best_other),
        k2_hardware_rank=1 + sum(x < k2 for x in other.values()),
        overall_winners=[
            k
            for k, v in data.items()
            if v["gate_to_exit_cycles"] == min(sw, k2, best_other)
        ],
        equal_gate_start_all=len({v["gate_start_tick"] for v in data.values()})
        == 1,
    )
    save(output / "ranking.json", result)
    print(
        (output / "summary.csv").read_text(),
        json.dumps(result, indent=2),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    run = commands.add_parser(
        "run", help="capture ordinary QEMU and run six quotas"
    )
    run.add_argument("batch", type=Path, help="new batch directory")
    check = commands.add_parser(
        "check", help="verify existing raw files offline"
    )
    check.add_argument("batch", type=Path, help="completed batch directory")
    check.add_argument(
        "--output",
        type=Path,
        required=True,
        help="empty separate report directory",
    )
    opts = parser.parse_args()
    batch = opts.batch.resolve()
    extra = Path(os.environ["DASICS_EXTRA_BATCH"]).resolve()
    spec = (
        Path(
            os.environ.get("V5_SPEC_ROOT", REPO / "tests/test-progs/spec")
        ).resolve()
        / "riscv-bzip2"
    )
    inp = official_input(spec)
    qemu = batch / "qemu"
    symbols = guest_symbols(extra / "mainsort/guest")
    base = profile(extra / "mainsort/program/k0/m5out/config.ini")

    if opts.action == "run":
        model = (
            Path(os.environ["DASICS_LOAN_BUDGET_BATCH"]).resolve()
            / "model/build/RISCV_DASICS/gem5.opt"
        )
        for path in (
            model,
            extra / "common/config.py",
            extra / "common/observer.so",
            spec / "build/bzip2.elf",
            inp,
            spec / "data/train/output" / (FILENAME + ".out"),
        ):
            fail(path.is_file(), f"Missing {path}")
        batch.mkdir(parents=True, exist_ok=False)
        subprocess.run(
            [
                sys.executable,
                "-B",
                SUITE / "real_spec_borrowing/bzip-main-sort/capture_call.py",
                spec,
                "byoudoin",
                "--output",
                qemu,
            ],
            check=True,
        )
        capture = read(qemu / "verification.json")
        ref = verify_reference(spec, qemu)
        fail(
            capture["first_call"] == ref["first_call"]
            and capture["status"] == "PASS"
            and capture["official_output_match"]
            and capture["regions"]["budget"]["values"]
            == [ref["algorithm_budget_in"], ref["algorithm_budget_out"]],
            "Ordinary capture disagrees with reference",
        )
        save(qemu / "verification.json", capture | ref)
        with concurrent.futures.ThreadPoolExecutor(len(MODES)) as pool:
            jobs = {
                m: pool.submit(
                    run_one, batch / m, model, extra, inp, symbols, ref, base
                )
                for m in MODES
            }
            data = {m: job.result() for m, job in jobs.items()}
        evaluate(data, ref, batch)
    else:
        output = opts.output.resolve()
        fail(
            not output.is_relative_to(batch),
            "Keep reports outside the raw batch",
        )
        output.mkdir(parents=True, exist_ok=True)
        fail(not any(output.iterdir()), "Report directory must be empty")
        ref = verify_reference(spec, qemu)
        recorded = read(qemu / "verification.json")
        fail(
            all(recorded[k] == v for k, v in ref.items()),
            "Recorded QEMU reference differs",
        )

        # Archived configs and manifests retain the launch machine's absolute
        # paths even when the raw batch is later copied to a different tree.
        sw = read(batch / "sw/manifest.json")
        guest = Path(sw["executable"]).parent
        runs = Path(sw["guest_cwd"]).parents[1]
        batch_at_launch = Path(sw["host_cwd"]).parents[1]
        data = {}
        for mode in MODES:
            case = batch / mode
            fail(
                (case / "exit-code").read_text().strip() == "0",
                f"{case}: failed measurement",
            )
            data[mode] = check_case(
                case, symbols, ref, base, guest, runs, batch_at_launch
            )
        evaluate(data, ref, output)
        fail(
            filecmp.cmp(
                output / "summary.csv", batch / "summary.csv", shallow=False
            ),
            "Recomputed CSV differs from the recorded summary",
        )
        fail(
            read(output / "ranking.json") == read(batch / "ranking.json"),
            "Recomputed ranking differs from the recorded result",
        )


if __name__ == "__main__":
    main()
