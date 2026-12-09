# SPDX-License-Identifier: BSD-3-Clause
"""Capture the ordinary first mainSort call and check SPEC output."""

import argparse
import hashlib
import json
import os
import stat
import subprocess
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "ordinary",
        type=Path,
        help="prepared riscv-bzip2 case with licensed test data",
    )
    parser.add_argument("dataset", choices=("program", "dryer", "byoudoin"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()
    filename, size, subset, output_subset = {
        "program": ("input.program", "5", "all", "test"),
        "dryer": ("dryer.jpg", "2", "test", "test"),
        "byoudoin": ("byoudoin.jpg", "5", "train", "train"),
    }[args.dataset]
    outputs = HERE if args.dataset == "program" else HERE / args.dataset
    out = (args.output or outputs / "capture").resolve()
    case = args.ordinary.resolve()
    elf = case / "build/bzip2.elf"
    inp = case / "data" / subset / "input" / filename
    ref = case / "data" / output_subset / "output" / (filename + ".out")
    for p in (elf, inp, ref):
        if not p.is_file():
            raise FileNotFoundError(p)
    lines = subprocess.check_output(
        ["riscv64-linux-gnu-nm", "-n", elf], text=True
    ).splitlines()
    (start,) = (
        line.split()[0] for line in lines if line.endswith(" t mainSort")
    )
    out.mkdir(parents=True, exist_ok=False)
    work = out / "work"
    work.mkdir()
    (work / filename).symlink_to(inp)
    # The private directory also keeps the UNIX socket path within sockaddr_un.
    with (
        tempfile.TemporaryDirectory(prefix="main-sort-gdb-") as tmp,
        (work / (filename + ".out")).open("wb") as output,
        (work / (filename + ".err")).open("wb") as err,
    ):
        sock = Path(tmp) / "gdb.sock"
        env = dict(
            os.environ,
            BZIP_CAPTURE_OUT=str(out),
            BZIP_CAPTURE_SOCKET=str(sock),
            BZIP_MAIN_SORT_PC=start,
            BZIP_GUEST_ARGV=json.dumps([filename, size]),
            LC_ALL="C",
        )
        with subprocess.Popen(
            ["qemu-riscv64", "-g", str(sock), elf, filename, size],
            cwd=work,
            env=env,
            stdout=output,
            stderr=err,
        ) as guest:
            try:
                deadline = time.monotonic() + 10
                while not (
                    sock.exists() and stat.S_ISSOCK(sock.stat().st_mode)
                ):
                    if guest.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError(
                            f"QEMU did not open its local debugger socket; see {err.name}"
                        )
                    time.sleep(0.05)
                with (out / "gdb.log").open("wb") as log:
                    subprocess.run(
                        [
                            "gdb-multiarch",
                            "-q",
                            "-nx",
                            "-batch",
                            "-iex",
                            "set auto-load off",
                            elf,
                            "-x",
                            HERE / "read_call.gdb",
                        ],
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        check=True,
                        timeout=args.timeout,
                        cwd=work,
                        env=env,
                    )
                ret = guest.wait(timeout=args.timeout)
                if ret != 0:
                    raise RuntimeError(f"QEMU exited with {ret}")
            finally:
                if guest.poll() is None:
                    guest.kill()
                    guest.wait()
    assert (
        work / (filename + ".out")
    ).read_bytes() == ref.read_bytes(), (
        "Expected official compression+decompression result"
    )
    assert not (work / (filename + ".err")).stat().st_size, str(
        work / (filename + ".err")
    )
    call = json.loads((out / "call.json").read_text())
    checks = {}
    for name, info in call["regions"].items():
        pre = (out / "before" / f"{name}.bin").read_bytes()
        post = (out / "after" / f"{name}.bin").read_bytes()
        assert len(pre) == len(post) == info["nbytes"]
        checks[name] = {
            "bytes": len(post),
            "before": hashlib.sha256(pre).hexdigest(),
            "after": hashlib.sha256(post).hexdigest(),
            "changed": post != pre,
        }
        if name == "budget":
            checks[name]["values"] = [
                int.from_bytes(v, "little", signed=True) for v in (pre, post)
            ]
        if name == "block":
            assert (
                pre[: call["nblock"]] == post[: call["nblock"]]
            ), "mainSort altered original input block"
    verification = {
        "status": "PASS",
        "official_output_match": True,
        "source": "original RV64 ELF under QEMU",
        "first_call": call,
        "regions": checks,
    }
    (out / "verification.json").write_text(
        json.dumps(verification, indent=2) + "\n"
    )
    print(json.dumps(verification, indent=2))


if __name__ == "__main__":
    main()
