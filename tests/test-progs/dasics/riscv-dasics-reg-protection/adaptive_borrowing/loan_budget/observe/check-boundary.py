"""Check the original saved value across the macroblock observation boundary."""

import csv
import sys
from pathlib import Path


def check(path, resolution):
    with path.open() as stream:
        events = list(csv.DictReader(stream))

    (start,) = (
        r for r in events if r["event"] == "live_begin" and r["arch"] == "8"
    )
    key = (
        "origin_sn",
        "slot",
        "generation",
        "call",
        "function",
        "tid",
        "bank",
        "arch",
    )
    version = [r for r in events if all(r[k] == start[k] for k in key)]
    assert [r["event"] for r in version] == [
        "save",
        "live_begin",
        resolution,
    ], version
    save, boundary, use = version
    assert save["phase"] == "warmup"
    assert boundary["phase"] == use["phase"] == "roi"
    assert all(r["origin_phase"] == "warmup" for r in version)
    assert int(save["sn"]) == int(start["origin_sn"])
    assert int(save["tick"]) < int(start["tick"]) <= int(use["tick"])
    print(f"PASS {resolution} of s0 from SAVE {save['sn']} at {start['slot']}")


if __name__ == "__main__":
    check(Path(sys.argv[1]), {"0": "load", "1": "overwrite"}[sys.argv[2]])
