# SPDX-License-Identifier: BSD-3-Clause
import ctypes
import json
from pathlib import Path


def enable_prefix_probes():
    """Register after m5.instantiate and flush at each simulation exit."""
    import m5

    lib = ctypes.CDLL(str(Path(__file__).with_name("libprefix_observer.so")))
    lib.install_prefix.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    lib.install_prefix.restype = ctypes.c_int
    lib.snapshot_prefix.restype = ctypes.c_uint64
    start, run = m5.instantiate, m5.simulate
    out = Path(m5.options.outdir).resolve()
    snapshots = []

    def registered(*args, **kwargs):
        result = start(*args, **kwargs)
        rc = lib.install_prefix(
            bytes(out / "prefix-events.csv"),
            bytes(out / "borrower-retire.csv"),
        )
        if rc:
            raise RuntimeError(
                f"Cannot register Rename/Commit observers ({rc})"
            )
        (out / "prefix-armed.json").write_text(
            json.dumps(
                dict(
                    listeners=["system.cpu.Rename", "system.cpu.Commit"],
                    start_tick=int(m5.curTick()),
                )
            )
            + "\n"
        )
        return result

    def observed(*args, **kwargs):
        result = run(*args, **kwargs)
        snapshots.append(
            dict(
                tick=int(m5.curTick()),
                cause=result.getCause(),
                events=lib.snapshot_prefix(),
            )
        )
        (out / "prefix-checkpoints.json").write_text(
            json.dumps(snapshots, indent=2) + "\n"
        )
        return result

    m5.instantiate, m5.simulate = registered, observed
