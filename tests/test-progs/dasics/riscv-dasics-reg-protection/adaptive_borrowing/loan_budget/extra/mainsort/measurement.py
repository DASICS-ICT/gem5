# SPDX-License-Identifier: BSD-3-Clause
import concurrent.futures
import os
import subprocess
import traceback

from mainsort import (
    BUDGET,
    COMMON,
    DATA,
    HERE,
    MODEL,
    OLD,
    REPO,
    SPEC,
    eq,
    now,
    read,
    require,
    save,
    write_csv,
)
from sortcheck import check_case


def single_input(dataset, mode):
    fresh = HERE / dataset / mode
    work = fresh / "work"
    out = fresh / "m5out"
    filename, size, subset = DATA[dataset]
    sw = mode == "sw"
    elf = HERE / "guest" / ("sw.elf" if sw else "hw.elf")
    markers = HERE / "guest" / ("sw.markers.json" if sw else "hw.markers.json")
    command = [
        str(MODEL),
        "--listener-mode=off",
        f"--outdir={out}",
        str(COMMON / "config.py"),
        "--workdir",
        str(work),
        "--stdout",
        str(work / "stdout"),
        "--stderr",
        str(work / "stderr"),
        str(elf),
        filename,
        size,
    ]
    manifest = dict(
        dataset=dataset,
        mode=mode,
        elf=str(elf),
        budget=BUDGET[mode],
        sim=str(MODEL),
        symbols=str(markers),
        command=command,
    )
    if (fresh / "exit-code").exists() and (
        fresh / "exit-code"
    ).read_text().strip() == "0":
        require(
            read(fresh / "manifest.json") == manifest,
            "Different previous experiment",
        )
        check_case(dataset, mode)
        return
    fresh.mkdir(exist_ok=False, parents=True)
    work.mkdir()
    (fresh / "started_at").write_text(now() + "\n")
    try:
        (work / filename).symlink_to(
            SPEC / "data" / subset / "input" / filename
        )
        save(fresh / "manifest.json", manifest)
        env = os.environ | dict(
            EXTRA_MODE=mode,
            DASICS_BUDGET=str(BUDGET[mode]),
            EXTRA_GUEST_SYMBOLS=str(markers),
            GEM5_REPO_DIR=str(REPO),
            DASICS_BUDGET_EVENTS=str(fresh / "budget-events.csv"),
            LC_ALL="C",
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
        )
        print(now(), "START", dataset, mode, flush=True)
        with (fresh / "gem5.log").open("w") as f:
            proc = subprocess.run(
                command, cwd=work, env=env, stdout=f, stderr=subprocess.STDOUT
            )
        (fresh / "guest.exit").write_text(str(proc.returncode) + "\n")
        proc.check_returncode()
        check_case(dataset, mode)
        (fresh / "exit-code").write_text("0\n")
        print(now(), "PASS", dataset, mode, flush=True)
    except Exception:
        (fresh / "failure.txt").write_text(traceback.format_exc())
        (fresh / "exit-code").write_text("1\n")
        raise
    finally:
        (fresh / "finished_at").write_text(now() + "\n")


def measure():
    require(
        (HERE / "prepared").is_file(), "Prepare the reference and guest first"
    )
    require(
        MODEL.is_file() and (COMMON / "observer.so").is_file(),
        "Need budget model and observer",
    )
    jobs = [
        (d, k)
        for d in DATA
        for k in ("sw", "unlimited", "k0", "k1", "k2", "k4")
    ]
    failed = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {pool.submit(single_input, *job): job for job in jobs}
        for fut in concurrent.futures.as_completed(futures):
            try:
                fut.result()
            except Exception as exc:
                failed.append((futures[fut], str(exc)))
    require(not failed, failed)


def report():
    table = []
    for d in DATA:
        checks = {m: check_case(d, m) for m in BUDGET}
        sw = checks["sw"]
        k0 = checks["k0"]
        inf = checks["unlimited"]
        old_reference = read(
            (OLD if d == "program" else OLD / "dryer") / "comparison.json"
        )
        old_cycles = old_reference["cycles"]
        baseline = dict(
            software_elf_byte_identical=eq(
                HERE / "guest/sw.elf", OLD / "build/sw.elf"
            ),
            software_gate_matches=sw["gate_cycles"]
            == old_cycles["gate_cycles"]["sw"],
            software_exit_matches=sw["gate_to_exit_cycles"]
            == old_cycles["gate_to_guest_exit_cycles"]["sw"],
            old_sw_gate=old_cycles["gate_cycles"]["sw"],
            new_sw_gate=sw["gate_cycles"],
            old_sw_exit=old_cycles["gate_to_guest_exit_cycles"]["sw"],
            new_sw_exit=sw["gate_to_exit_cycles"],
            old_unconfigured_hw_gate=old_cycles["gate_cycles"]["on"],
            new_configured_hw_gate=inf["gate_cycles"],
            old_unconfigured_hw_exit=old_cycles["gate_to_guest_exit_cycles"][
                "on"
            ],
            new_configured_hw_exit=inf["gate_to_exit_cycles"],
            previous_guest_argv0_bytes=len(str(OLD / "build/sw.elf")),
            current_guest_argv0_bytes=len(str(HERE / "guest/sw.elf")),
            k0_retired_save=k0["save_retired"],
            k0_retired_load=k0["load_retired"],
        )
        save(HERE / d / "baselines.json", baseline)
        previous = None
        for mode in BUDGET:
            row = checks[mode].copy()
            row["exit_saved_vs_sw"] = (
                sw["gate_to_exit_cycles"] - row["gate_to_exit_cycles"]
            )
            row["exit_saved_vs_sw_pct"] = (
                100 * row["exit_saved_vs_sw"] / sw["gate_to_exit_cycles"]
            )
            row["gate_saved_vs_sw"] = sw["gate_cycles"] - row["gate_cycles"]
            row["exit_saved_vs_k0"] = (
                k0["gate_to_exit_cycles"] - row["gate_to_exit_cycles"]
            )
            row["exit_saved_vs_previous"] = (
                ""
                if previous is None
                else previous["gate_to_exit_cycles"]
                - row["gate_to_exit_cycles"]
            )
            row["gate_saved_vs_previous"] = (
                ""
                if previous is None
                else previous["gate_cycles"] - row["gate_cycles"]
            )
            table.append(row)
            if mode != "sw":
                previous = row
    write_csv(HERE / "results.csv", table)
    print((HERE / "results.csv").read_text())
