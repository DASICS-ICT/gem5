# SPDX-License-Identifier: BSD-3-Clause
"""Run fresh, isolated scalar protection regressions and keep every exit code."""

import datetime
import shlex
import subprocess
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

B = Path(__file__).resolve().parent
REG = B.parents[2]
SUITE = REG.parent / "riscv-dasics-save-prefix"
SRC = SUITE / "src"
ROOT = REG.parents[3]
GEM = ROOT / "build/RISCV_DASICS/gem5.opt"
SINGLE = """retire squash retain-before-capture retain-squash retain-after-write
load load-squash first-rmw first-rmw-squash leave-squash sequential-calls
bounds bounds-store bounds-s1 bounds-s1-store fpr-save-squash fpr-save-forward
dual-load-free0 dual-load-free1 dual-load-same dual-load-squash dual-load-replay dual-load-fault
fpr-fma-free0 fpr-fma-free1 fpr-fma-same fpr-fma-squash fpr-fma-replay fpr-mixed-fsd""".split()
ALL = ["gpr-" + str(i) for i in range(1, 32)] + [
    "fpr-" + str(i) for i in range(32)
]
POLICIES = ["limits", "edges", "nonbranch", "regloan", "protection"]


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def one(name):
    loc = OUT / name
    loc.mkdir()
    log = loc / "run.log"
    with log.open("x") as f:
        rc = 1

        def run(cmd, timeout=160):
            print(now(), shlex.join(list(map(str, cmd))), file=f, flush=True)
            res = subprocess.run(
                cmd,
                cwd=ROOT,
                stdout=f,
                stderr=subprocess.STDOUT,
                timeout=timeout,
            )
            print(now(), "exit", res.returncode, file=f, flush=True)
            res.check_returncode()

        def check(s):
            if s not in log.read_text(errors="replace"):
                raise RuntimeError("Expected " + s)

        try:
            if name in ("edges", "nonbranch"):
                case = "retained" if name == "nonbranch" else "edges"
                run(
                    [
                        "bash",
                        SUITE / "regressions" / case / "run.sh",
                        loc / "checks",
                    ],
                    timeout=400,
                )
            elif name == "regloan":
                run(
                    [
                        sys.executable,
                        "-B",
                        REG / "regloan_cfg/run.py",
                        loc / "checks",
                    ]
                )
            elif name == "limits":
                run(
                    [
                        sys.executable,
                        "-B",
                        SUITE / "regressions/run_limits.py",
                        "--run",
                        loc / "checks",
                        "--jobs",
                        "19",
                    ],
                    timeout=480,
                )
            elif name == "protection":
                dest = loc / "build/riscv-dasics-reg-protection"
                run(
                    [
                        "make",
                        "-j",
                        "10",
                        "-C",
                        REG / "src",
                        "all",
                        f"OUT={dest}",
                    ]
                )
                src = loc / "src"
                src.mkdir()
                (src / "run.py").write_bytes((REG / "src/run.py").read_bytes())
                run(
                    [
                        sys.executable,
                        "-B",
                        src / "run.py",
                        "--repo",
                        ROOT,
                        "--gem5",
                        GEM,
                        "--config",
                        ROOT / "configs/dasics/riscv_dasics_o3_v5_full.py",
                        "--outdir",
                        loc / "checks",
                        "--cpu",
                        "v5_full",
                    ]
                )
            else:
                elf = loc / "guest.elf"
                case = name
                opts = []
                if name in ALL:
                    case, idx = name.split("-")
                    opts.append(f"{case.upper()}_INDEX={idx}")
                if case.startswith("mix-"):
                    mode = case[4:]
                    case = "concurrent"
                    flag = {
                        "mix": "",
                        "fault": "-DFAULT_AT=12",
                        "branch": "-DBRANCH_AT=13",
                    }[mode]
                    opts.append(f"CPPFLAGS={flag}")
                run(
                    [
                        "make",
                        "--no-print-directory",
                        "-C",
                        SRC,
                        "all",
                        "CPU=v5_full",
                        f"SAVE_CASE={case}",
                        f"OUT={elf}",
                        *opts,
                    ]
                )
                cmd = [
                    sys.executable,
                    "-B",
                    SRC / "check_prefix.py",
                    "--case",
                    case,
                    "riscv64-linux-gnu-nm",
                    GEM,
                    SRC / "config.py",
                    elf,
                    "--outdir",
                    loc,
                ]
                if case == "concurrent":
                    cmd += ["--limit-regression", mode]
                run(cmd)
                check("because semi:ADP_Stopped_ApplicationExit.")
                check("[OK] DASICS register protection:")
            rc = 0
        except Exception as exc:
            rc = getattr(exc, "returncode", 1)
            traceback.print_exc(file=f)
        (loc / "exit-code").write_text(str(rc) + "\n")
        print(now(), name, rc, file=f)
        print(now(), "PASS" if rc == 0 else "FAIL", name, rc, flush=True)
    return (name, rc)


if __name__ == "__main__":
    OUT = Path(sys.argv[1]).resolve()
    OUT.mkdir()
    groups = {
        "all": SINGLE + ALL + POLICIES,
        "quick": SINGLE
        + [
            "gpr-1",
            "gpr-8",
            "gpr-31",
            "fpr-0",
            "fpr-31",
            "mix-mix",
            "mix-branch",
            "mix-fault",
            "nonbranch",
            "edges",
        ],
        "index": ALL,
        "base": POLICIES,
    }
    tests = [
        x for arg in sys.argv[2:] or ["all"] for x in groups.get(arg, [arg])
    ]
    assert len(set(tests)) == len(tests)
    print("ROOT", ROOT, "START", now(), len(tests), flush=True)
    output = []
    for group, count in [
        ([t for t in tests if t in POLICIES], 5),
        ([t for t in tests if t not in POLICIES], 40),
    ]:
        with ThreadPoolExecutor(count) as pool:
            output.extend(pool.map(one, group))
    (OUT / "status.tsv").write_text(
        "case\texit_code\n" + "".join(f"{k}\t{v}\n" for k, v in output)
    )
    bad = [k for k, v in output if v]
    print(len(tests) - len(bad), "of", len(tests), "passed. Failed", bad)
    sys.exit(int(bool(bad)))
