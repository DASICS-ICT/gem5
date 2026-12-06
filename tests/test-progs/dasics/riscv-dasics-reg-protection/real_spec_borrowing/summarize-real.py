# SPDX-License-Identifier: BSD-3-Clause
import configparser
import csv
import json
import re
from pathlib import Path

base = Path(__file__).resolve().parent


def load(p):
    return json.loads(p.read_text())


def cpu(m, policy):
    cfg = configparser.ConfigParser(interpolation=None)
    assert cfg.read(m / "config.ini")
    c = cfg["system.cpu"]
    assert [
        c.getint(k)
        for k in [
            "numROBEntries",
            "numPhysIntRegs",
            "numPhysFloatRegs",
            "numThreads",
        ]
    ] == [96, 128, 160, 1]
    assert (
        c.getboolean("dasicsSaveProbe") == (policy == "on")
        and c.getint("dasicsNumBorrowCandidates") == 31
    )
    data = (m / "stats.txt").read_text()

    def stat(k):
        vals = re.findall(
            r"^system\.cpu\." + re.escape(k) + r"\s+(\d+)", data, re.M
        )
        return int(vals[-1]) if vals else 0

    return (
        cfg["system.cpu.workload"]["executable"],
        stat("rename.fullRegistersEvents"),
        stat("numCycles"),
    )


rows = []
for name, case, source, js in [
    ("mainSort", "input.program 5", "bzip-main-sort", "comparison.json"),
    ("mainSort", "dryer.jpg 2", "bzip-main-sort/dryer", "comparison.json"),
    ("dct_luma_16x16", "foreman, first 256", "h264-dct", "summary.json"),
    ("find_distortion", "foreman, first frame", "h264-dist", "summary.json"),
]:
    root = base / source
    report = load(root / js)
    bzip = name == "mainSort"
    if bzip:
        prefix = report["prefix"]
        num = 1
        cycles = report["cycles"]["gate_cycles"]
        counts = [
            prefix["injected_SAVE"],
            prefix["committed_SAVE"],
            prefix["committed_LOAD"],
            prefix["body_borrowers"],
        ]
        endpoint = report["borrowing_saved_through_exit"]
        calls_affected = int(counts[-1] > 0)
    else:
        num = report["all"]["calls"]
        cycles = {
            k: sum(
                int(r[k])
                for r in csv.DictReader((root / "paired-calls.csv").open())
            )
            / num
            for k in ["sw", "off", "on"]
        }
        counts = [
            sum(v for k, v in report["prefixes"].items() if k.startswith(s))
            for s in ["SAVE_inject_", "SAVE_retire_", "LOAD_retire_"]
        ] + [report["body_borrowers"]]
        calls_affected = report["with_retired_B_borrow"]["calls"]
        endpoint = report["whole"]["off"] - report["whole"]["on"]
    stats = {
        k: cpu((root / "runs" / k if bzip else root / k) / "m5out", k)
        for k in ("sw", "off", "on")
    }
    assert stats["off"][0] == stats["on"][0]
    off, on = cycles["off"], cycles["on"]
    rows.append(
        dict(
            function=name,
            input=case,
            calls=num,
            sw=cycles["sw"],
            off=off,
            on=on,
            borrow_saved=off - on,
            borrow_saved_pct=100 * (off - on) / off,
            protect_saved=cycles["sw"] - on,
            protected_calls_with_retired_body_borrower=calls_affected,
            save_injected=counts[0],
            save_retired=counts[1],
            load_retired=counts[2],
            body_borrowers=counts[3],
            off_rename_reject_events=stats["off"][1],
            on_rename_reject_events=stats["on"][1],
            whole_off=stats["off"][2],
            whole_on=stats["on"][2],
            whole_saved=stats["off"][2] - stats["on"][2],
            gate_to_exit_saved=endpoint if bzip else "",
            detail=source + "/" + js,
        )
    )
with (base / "real-function-comparison.csv").open("w", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=rows[0].keys())
    writer.writeheader()
    writer.writerows(rows)
for r in rows:
    print(
        r["function"],
        r["input"],
        r["body_borrowers"],
        r["borrow_saved"],
        r["protect_saved"],
        r["whole_saved"],
    )
