# SPDX-License-Identifier: BSD-3-Clause
"""Pair isolated full v5_full runs on one model and one ELF per workload."""

import argparse
import csv
import datetime
import filecmp
import json
import os
import re
import shlex
import subprocess
import traceback
from collections import (
    Counter,
    defaultdict,
)
from concurrent.futures import (
    ThreadPoolExecutor,
    as_completed,
)
from pathlib import Path

from validate import (
    check_config,
    exit_tick,
    save_csv,
)

HERE = Path(__file__).resolve().parent
BATCH = HERE.parent
RUNS = BATCH.parent
REPO = HERE.parents[7]
MODEL = BATCH / "model"
GEM5 = MODEL / "build/RISCV_DASICS/gem5.opt"
SPEC = REPO.parent / "gem5-dasics/tests/test-progs/spec"
# Submit high-cost groups first, based on the previous five-way batch.
WORKLOADS = (
    "fallback",
    "chroma",
    "dryer",
    "setup",
    "dist",
    "dct",
    "program",
    "byoudoin",
)
VERSIONS = (
    "OFF",
    "R02",
    "R03",
    "R0U",
    "R12",
    "R13",
    "R1U",
    "C02",
    "C03",
    "C0U",
    "C12",
    "C13",
    "C1U",
)


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def write_json(path, obj):
    with path.open("x") as stream:
        json.dump(obj, stream, indent=2)
        stream.write("\n")


def config_env(case, version):
    assert version in VERSIONS
    tag = "C0U" if version == "OFF" else version
    return {
        "XK_RELEASE": "capture" if tag[0] == "C" else "retire",
        "XK_X": tag[1],
        "XK_K": "unlimited" if tag[2] == "U" else tag[2],
        "XK_LOG": str(case / "xk.csv"),
    }


def configured_header(env, enabled):
    return (
        f"# release={env['XK_RELEASE']} x={env['XK_X']} "
        f"k={env['XK_K']} enabled={int(enabled)}"
    )


def protocols():
    spec = Path(os.environ.get("SPEC_DIR", SPEC)).resolve()
    raw = (HERE / "protocol.json").read_text()
    archive = json.loads(
        raw.replace("@RUNS@", str(RUNS)).replace("@SPEC@", str(spec))
    )
    assert set(archive) == set(WORKLOADS)
    for modes in archive.values():
        # Preserve all guest-visible inputs, including paths and the gate ELF.
        assert modes["off"] == dict(
            modes["immediate"],
            mode="off",
            guest_policy=modes["immediate"]["guest_policy"]
            + "; CPU loan disabled",
        )
    return {name: info["immediate"] for name, info in archive.items()}


def check_files(base):
    guest = Path(base["guest_cwd"])
    assert guest.is_absolute() and guest.resolve() == guest
    if not guest.is_dir():
        raise NotADirectoryError(guest)
    assert base["calls"] > 0 and base["mode"] == "immediate"
    assert {"start", "body", "end"} <= base["markers"].keys()
    assert all(isinstance(v, int) for v in base["markers"].values())
    assert base["output_references"]
    if base["workload"] == "chroma":
        assert (
            base["body_range"] == [0xB7430, 0xB76E8] and base["calls"] == 256
        )
    inputs = base["input_files"]
    refs = base["output_references"]
    assert not inputs.keys() & refs.keys()
    for name in (*inputs, *refs):
        path = Path(name)
        assert not path.is_absolute() and ".." not in path.parts and path.parts
    for file in (base["executable"], *inputs.values(), *refs.values()):
        if not Path(file).is_absolute() or not Path(file).is_file():
            raise FileNotFoundError(file)
    if base.get("stdin"):
        assert Path(base["stdin"]).is_file()


def cases(workloads, versions):
    archive = protocols()
    for workload in workloads:
        if workload in archive:
            base = archive[workload]
        else:
            assert re.fullmatch(r"[a-zA-Z0-9_-]+", workload)
            pilot = BATCH / "pilots" / workload / "manifest.json"
            base = json.loads(pilot.read_text())
        assert base["workload"] == workload
        check_files(base)
        for version in versions:
            case = HERE / version / workload
            # mode describes whether the CPU permits any loans. Actual x, K
            # and the IQ release point are independent model controls.
            yield case, dict(
                base,
                mode="off" if version == "OFF" else "immediate",
                version=version,
                simulator=str(GEM5),
                xk_env=config_env(case, version),
            )


def command(case, manifest):
    work = case / "work"
    cmd = [
        manifest["simulator"],
        "--listener-mode=off",
        f"--outdir={case / 'm5out'}",
        "--debug-file=events.gz",
        str(HERE / "config.py"),
        "--workdir",
        manifest["guest_cwd"],
        "--stdout",
        str(work / "stdout"),
        "--stderr",
        str(work / "stderr"),
    ]
    if manifest.get("stdin"):
        cmd.extend(["--stdin", manifest["stdin"]])
    return cmd + [manifest["executable"], *manifest["argv"]]


def check_run(case, manifest):
    assert json.loads((case / "manifest.json").read_text()) == manifest, case
    assert json.loads((case / "command.json").read_text()) == command(
        case, manifest
    )
    assert (case / "exit-code").read_text().strip() == "0", case
    assert (case / "started_at").stat().st_size > 0
    assert (case / "finished_at").stat().st_size > 0
    check_config(case, manifest)
    expected = config_env(case, manifest["version"])
    assert manifest["xk_env"] == expected
    with (case / "xk.csv").open() as stream:
        header = stream.readline().strip()
        assert header == configured_header(
            expected, manifest["version"] != "OFF"
        ), (case, header, expected)
        assert "," in stream.readline()
    for name, src in manifest["input_files"].items():
        assert (case / "work" / name).samefile(src), (case, name)
    for name, ref in manifest["output_references"].items():
        actual = case / "work" / name
        assert actual.is_file() and not actual.samefile(ref), (case, name)
        if not filecmp.cmp(actual, ref, shallow=False):
            raise ValueError(f"Guest output {name} differs from {ref}")
    for name in (
        "path.csv",
        "timeline.csv",
        "committed.csv",
        "events.gz",
        "stats.txt",
    ):
        assert (case / "m5out" / name).stat().st_size > 0, (case, name)
    return exit_tick(case)


def verify(case, manifest, *, resume):
    end_tick = check_run(case, manifest)
    refs = manifest["output_references"]
    # Retained wrong-path backups can originate from nonretired SAVEs.
    # Count retired operations separately from the recovery analysis.
    markers = defaultdict(list)
    counts = Counter()
    loads = []
    last_tick = last_sn = -1
    with (case / "m5out/committed.csv").open() as stream:
        for row in csv.DictReader(stream):
            tick, sn = int(row["tick"]), int(row["sn"])
            assert last_tick <= tick <= end_tick and sn >= last_sn
            assert tick % 500 == 0
            last_tick, last_sn = tick, sn
            kind = row["kind"]
            counts[kind] += 1
            if kind == "marker":
                label = row["label"]
                assert manifest["markers"][label] == int(row["pc"], 0)
                markers[label].append(tick)
            elif kind == "LOAD":
                loads.append(tick)

    if manifest["mode"] in ("sw", "off"):
        assert not (counts["SAVE"] or counts["LOAD"] or counts["borrower"])
    n = manifest["calls"]
    for name in manifest["markers"]:
        expected = 0 if name in ("failure", "b_h264_fail") else n
        assert len(markers[name]) == expected, (name, len(markers[name]))
    starts, ends = markers["start"], markers["end"]
    assert len(starts) == len(ends) == len(markers["body"]) == n
    windows = []
    for i, (start, body, end) in enumerate(zip(starts, markers["body"], ends)):
        assert start <= body <= end and (not i or ends[i - 1] <= start)
        windows.append(
            dict(
                call=i + 1,
                start_tick=start,
                end_tick=end,
                window_cycles=(end - start) // 500,
            )
        )
    assert end_tick % 500 == 0
    full = (end_tick - starts[0]) // 500
    gate = sum(row["window_cycles"] for row in windows)
    assert 0 < gate <= full
    result = {
        key: manifest[key]
        for key in ("workload", "version", "mode", "guest_policy", "calls")
    }
    result.update(
        xk_env=manifest["xk_env"],
        first_gate_tick=starts[0],
        final_return_tick=ends[-1],
        exit_tick=end_tick,
        window_cycles=gate,
        full_cycles=full,
        outside_windows_cycles=full - gate,
        retired_save=counts["SAVE"],
        retired_borrower=counts["borrower"],
        retired_load=counts["LOAD"],
        saves_without_retired_borrower=counts["SAVE"] - counts["borrower"],
        last_load_tick=max(loads, default=0),
        loads_after_last_gate=sum(t > ends[-1] for t in loads),
        qemu_matches=len(refs),
    )
    if resume:
        assert json.loads((case / "verified.json").read_text()) == result, case
        with (case / "windows.csv").open(newline="") as stream:
            archived = [
                {k: int(v) for k, v in r.items()}
                for r in csv.DictReader(stream)
            ]
        assert archived == windows, case
    else:
        save_csv(case / "windows.csv", windows)
        write_json(case / "verified.json", result)
    return result


def run(case, manifest):
    case.mkdir(parents=True, exist_ok=False)
    work = case / "work"
    work.mkdir()
    for name, source in manifest["input_files"].items():
        local = work / name
        local.parent.mkdir(exist_ok=True, parents=True)
        local.symlink_to(source)
    cmd = command(case, manifest)
    env = (
        os.environ
        | {
            "REAL_CASE": str(case),
            "GEM5_REPO_DIR": str(MODEL),
            "PYTHONDONTWRITEBYTECODE": "1",
            "LC_ALL": "C",
            "OMP_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
        }
        | manifest["xk_env"]
    )
    write_json(case / "manifest.json", manifest)
    write_json(case / "command.json", cmd)
    started = now()
    (case / "started_at").write_text(started + "\n")
    print(started, "start", case.relative_to(HERE), flush=True)
    with (case / "gem5.log").open("x") as log:
        print(started, shlex.join(cmd), file=log)
        print(json.dumps(manifest["xk_env"]), file=log, flush=True)
        rc = 127
        try:
            result = subprocess.run(
                cmd,
                env=env,
                cwd=work,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            rc = result.returncode
        finally:
            finished = now()
            print(f"\n{finished} rc={rc}", file=log)
            (case / "exit-code").write_text(f"{rc}\n")
            (case / "finished_at").write_text(finished + "\n")
    result.check_returncode()
    try:
        return verify(case, manifest, resume=False)
    except Exception:
        (case / "validation-error.txt").write_text(traceback.format_exc())
        raise


def main():
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions enabled")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--jobs", type=int, default=1)
    p.add_argument("--versions", nargs="+", choices=VERSIONS, default=VERSIONS)
    p.add_argument("--workloads", nargs="+", default=WORKLOADS)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Check guest files and show the plan without starting gem5.",
    )
    mode.add_argument(
        "--resume",
        action="store_true",
        help="Revalidate completed runs and start only missing cases.",
    )
    mode.add_argument(
        "--verify-only",
        action="store_true",
        help="Revalidate selected runs without writing or starting gem5.",
    )
    args = p.parse_args()
    if args.jobs <= 0:
        p.error("--jobs must be positive")
    selected = list(cases(args.workloads, args.versions))
    if len({d for d, _ in selected}) != len(selected):
        p.error("Duplicate workload or version")
    if args.dry_run:
        for case, manifest in selected:
            print(
                case.relative_to(HERE),
                configured_header(
                    manifest["xk_env"], manifest["version"] != "OFF"
                ),
            )
        print(len(selected), "cases passed guest file preflight")
        return
    if not args.verify_only:
        if not GEM5.is_file() or not os.access(GEM5, os.X_OK):
            raise FileNotFoundError(GEM5)
        if not (HERE / "profile.so").is_file():
            raise FileNotFoundError(HERE / "profile.so")

    pending = []
    for case, manifest in selected:
        if args.verify_only or (args.resume and case.exists()):
            result = verify(case, manifest, resume=True)
            print(
                now(),
                "RECHECK",
                case.relative_to(HERE),
                result["full_cycles"],
                flush=True,
            )
        elif case.exists():
            raise FileExistsError(case)
        else:
            pending.append((case, manifest))

    print(
        now(),
        "Launching",
        len(pending),
        "of",
        len(selected),
        "cases with",
        args.jobs,
        "workers",
        flush=True,
    )
    failures = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        tasks = {
            pool.submit(run, case, manifest): str(case.relative_to(HERE))
            for case, manifest in pending
        }
        for task in as_completed(tasks):
            label = tasks[task]
            try:
                result = task.result()
            except Exception:
                failures.append(label)
                print(
                    now(), "FAILED", label, traceback.format_exc(), flush=True
                )
            else:
                print(now(), "PASS", label, result["full_cycles"], flush=True)
    if failures:
        raise RuntimeError(f"Failed runs: {', '.join(failures)}")
    print(now(), "All", len(selected), "cases verified", flush=True)


if __name__ == "__main__":
    main()
