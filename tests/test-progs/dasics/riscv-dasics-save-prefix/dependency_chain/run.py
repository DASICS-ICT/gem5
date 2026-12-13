# SPDX-License-Identifier: BSD-3-Clause
"""Run the same Sv39 guest on the retire and capture versions of O3."""

import argparse
import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
COMMON = HERE.parents[1] / "riscv-dasics-reg-protection/src"
CONFIG = HERE.parent / "src/config.py"
FLAGS = "O3RegPressure,IQ,IEW,LSQUnit"
LENGTHS = (0, 8, 16, 32, 64, 128)


def build(case):
    early, length = case
    root = args.output if early is None else args.output / f"early-{early}"
    path = root / str(length)
    path.mkdir(parents=True)
    elf = path / "chain.elf"
    command = [
        "riscv64-linux-gnu-gcc",
        "-march=rv64imafdc_zicsr",
        "-mabi=lp64d",
        "-nostdlib",
        "-nostartfiles",
        "-no-pie",
        "-static",
        "-Wl,--build-id=none",
        f"-I{COMMON}",
        f"-Wl,-T,{COMMON}/link.ld",
        f"-DCHAIN_LENGTH={length}",
        f"-DCALLS={args.calls}",
        f"-DPRESSURE_WRITES={args.pressure}",
        f"-DEARLY_WRITES={early or 0}",
        "-o",
        elf,
        HERE / "chain.S",
    ]
    with (path / "build.log").open("w") as log:
        print(shlex.join(map(str, command)), file=log, flush=True)
        subprocess.run(
            command, stdout=log, stderr=subprocess.STDOUT, check=True
        )
    for name, tool in (
        ("symbols.txt", ["nm", "-n"]),
        ("guest.asm", ["objdump", "-d"]),
    ):
        with (path / name).open("w") as f:
            subprocess.run(
                ["riscv64-linux-gnu-" + tool[0], *tool[1:], elf],
                stdout=f,
                check=True,
            )
    return elf


def run(pair):
    elf, variant = pair
    dest = elf.parent / variant
    dest.mkdir()
    flags = FLAGS if args.early_writes is None else FLAGS + ",O3RegProgress"
    command = [
        getattr(args, variant),
        "--listener-mode=off",
        f"--outdir={dest}",
        f"--debug-flags={flags}",
        "--debug-file=events.gz",
        CONFIG,
        elf,
    ]
    with (dest / "run.log").open("w") as log:
        print(
            datetime.now().astimezone().isoformat(),
            shlex.join(map(str, command)),
            file=log,
            flush=True,
        )
        rc = 124
        try:
            rc = subprocess.run(
                command, stdout=log, stderr=subprocess.STDOUT, timeout=120
            ).returncode
        finally:
            print(
                datetime.now().astimezone().isoformat(), f"rc={rc}", file=log
            )
            (dest / "exit-code").write_text(f"{rc}\n")
    out = (dest / "run.log").read_text()
    if (
        rc
        or "[OK] DASICS register protection: normal" not in out
        or "semi:ADP_Stopped_ApplicationExit" not in out
    ):
        raise RuntimeError(f"Check {dest / 'run.log'}")
    print(dest.relative_to(args.output), "passed guest checks", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("retire", "capture", "output"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--calls", type=int, default=36)
    parser.add_argument("--pressure", type=int, default=22)
    parser.add_argument(
        "--early-writes",
        type=int,
        nargs="+",
        help="Move this many pressure writes between the two groups of divides",
    )
    parser.add_argument("--lengths", nargs="+", type=int, default=LENGTHS)
    args = parser.parse_args()
    if args.early_writes and any(
        not 0 <= n <= args.pressure for n in args.early_writes
    ):
        parser.error("early writes must be between zero and --pressure")
    cases = [
        (n, length)
        for n in args.early_writes or [None]
        for length in args.lengths
    ]
    if len(set(cases)) != len(cases):
        parser.error("duplicate measurement case")
    args.output = args.output.resolve()
    args.output.mkdir(parents=True)
    with ThreadPoolExecutor(max_workers=12) as pool:
        elfs = list(pool.map(build, cases))
        list(
            pool.map(
                run, [(e, v) for e in elfs for v in ("retire", "capture")]
            )
        )
