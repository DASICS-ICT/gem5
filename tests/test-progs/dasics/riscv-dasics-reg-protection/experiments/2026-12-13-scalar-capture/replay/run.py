# SPDX-License-Identifier: BSD-3-Clause
"""Run and verify the paired, full-size O3 standalone measurements."""

import csv
import datetime
import filecmp
import json
import os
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
RUNS, REPO = HERE.parent, HERE.parents[6]
LATEST = REPO / "build/RISCV_DASICS/gem5.opt"
BINARIES = {
    "sw": LATEST,
    "off": LATEST,
    "retire": RUNS / "20261212-s0-capture-release-01/baseline/gem5.opt",
    "s0": RUNS / "20261213-all-scalar-capture-01/baseline/gem5.opt",
    "all": LATEST,
}
WORKLOADS = (
    "fallback",
    "setup",
    "dryer",
    "chroma",
    "dct",
    "dist",
    "byoudoin",
    "program",
)


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def write_json(path, obj):
    path.write_text(json.dumps(obj, indent=2) + "\n")


def cases():
    if RUNS.name != "runs" or RUNS.parent.name != "build":
        raise RuntimeError("Copy replay/ to a fresh build/runs/<batch> first")
    spec = Path(
        os.environ.get("SPEC_DIR", REPO / "tests/test-progs/spec")
    ).resolve()
    raw = (HERE / "protocol.json").read_text()
    cases_by_mode = json.loads(
        raw.replace("@RUNS@", str(RUNS)).replace("@SPEC@", str(spec))
    )
    for version, binary in BINARIES.items():
        if not os.access(binary, os.X_OK):
            raise FileNotFoundError(binary)
        library = (
            HERE
            / "observers"
            / (version if version in ("retire", "s0") else "all")
            / "profile.so"
        )
        if not library.is_file():
            raise FileNotFoundError(library)
    for kind in WORKLOADS:
        ref = None
        for version, binary in BINARIES.items():
            mode = version if version in ("sw", "off") else "immediate"
            base = cases_by_mode[kind][mode]
            assert base["workload"] == kind and base["mode"] == mode
            assert base["input_files"] and base["output_references"]
            identity = [
                base[key]
                for key in (
                    "argv0",
                    "argv",
                    "guest_cwd",
                    "input_files",
                    "output_references",
                    "body_range",
                    "calls",
                )
            ]
            if ref is None:
                ref = identity
            assert ref == identity, (kind, version, ref, identity)
            if not Path(base["guest_cwd"]).is_dir():
                raise NotADirectoryError(base["guest_cwd"])
            if kind == "chroma":
                assert base["body_range"] == [0xB7430, 0xB76E8]
            for path in (
                base["executable"],
                *base["input_files"].values(),
                *base["output_references"].values(),
            ):
                if not Path(path).is_file():
                    raise FileNotFoundError(path)
            case = HERE / version / kind
            if case.exists():
                raise FileExistsError(case)
            yield case, dict(base, version=version, simulator=str(binary))


def verify(case, manifest):
    cfg = check_config(case, manifest)
    assert cfg["system.cpu"]["dasicsMaxPendingBorrows"] == "0 0"
    end_tick = exit_tick(case)
    refs = manifest["output_references"]
    for name, ref in refs.items():
        if not filecmp.cmp(case / "work" / name, ref, shallow=False):
            raise ValueError(f"Guest output {name} differs from {ref}")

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
    save_csv(case / "windows.csv", windows)
    write_json(case / "verified.json", result)
    return result


def run(case, manifest):
    work = case / "work"
    work.mkdir(parents=True, exist_ok=False)
    for name, source in manifest["input_files"].items():
        (work / name).symlink_to(source)
    command = [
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
        manifest["executable"],
        *manifest["argv"],
    ]
    env = os.environ | {
        "REAL_CASE": str(case),
        "GEM5_REPO_DIR": str(REPO),
        "PYTHONDONTWRITEBYTECODE": "1",
        "LC_ALL": "C",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
    }
    write_json(case / "manifest.json", manifest)
    write_json(case / "command.json", command)
    started = now()
    (case / "started_at").write_text(started + "\n")
    print(f"{started} start {case.relative_to(HERE)}", flush=True)
    with (case / "gem5.log").open("x") as log:
        print(started, shlex.join(command), file=log, flush=True)
        rc = 127
        try:
            result = subprocess.run(
                command,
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
        return verify(case, manifest)
    except Exception:
        (case / "validation-error.txt").write_text(traceback.format_exc())
        raise


def main():
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions enabled")
    jobs = list(cases())
    failures = []
    with ThreadPoolExecutor(max_workers=40) as pool:
        pending = {
            pool.submit(run, case, manifest): str(case.relative_to(HERE))
            for case, manifest in jobs
        }
        for task in as_completed(pending):
            label = pending[task]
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
    print(now(), "All 40 cases verified", flush=True)


if __name__ == "__main__":
    main()
