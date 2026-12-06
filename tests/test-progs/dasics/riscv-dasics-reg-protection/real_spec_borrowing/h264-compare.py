# SPDX-License-Identifier: BSD-3-Clause
import csv
import json
import sys
from collections import Counter
from pathlib import Path

root = Path(sys.argv[1]).resolve()
labels = ("sw", "off", "on")


def read(p):
    return json.loads(p.read_text())


def avg(v):
    return round(sum(v) / len(v), 6) if v else None


def analyze():
    results = {v: read(root / v / "result.json") for v in labels}
    rows = {
        v: list(csv.DictReader((root / v / "windows.csv").open()))
        for v in labels
    }
    n = len(rows["sw"])
    assert n and all(len(rows[v]) == n for v in labels)
    assert all(r["guest_digest_matches"] for r in results.values())
    if root.name == "h264-dct":
        assert len({r["sign_calls"] for r in results.values()}) == 1
    hit = set(results["on"]["calls_with_body_borrow"])
    calls = []
    for index, sv, cv, hv in zip(
        range(1, n + 1), *(rows[v] for v in labels), strict=True
    ):
        assert (
            index
            == int(sv["occurrence"])
            == int(cv["occurrence"])
            == int(hv["occurrence"])
        )
        sw, off, on = (int(r["cycles"]) for r in [sv, cv, hv])
        calls.append(
            dict(
                occurrence=index,
                sw=sw,
                off=off,
                on=on,
                borrower=index in hit,
                borrow_saved=off - on,
                protect_saved=sw - on,
            )
        )
    with (root / "paired-calls.csv").open("w") as f:
        w = csv.DictWriter(f, fieldnames=calls[0])
        w.writeheader()
        w.writerows(calls)
    out = {}
    for name, vals in [
        ("all", calls),
        ("with_retired_B_borrow", [r for r in calls if r["borrower"]]),
        ("other", [r for r in calls if not r["borrower"]]),
    ]:
        out[name] = {
            "calls": len(vals),
            **{
                k: avg([r[k] for r in vals])
                for k in ["sw", "off", "on", "borrow_saved", "protect_saved"]
            },
            "borrow_positive": sum(r["borrow_saved"] > 0 for r in vals),
            "borrow_zero": sum(r["borrow_saved"] == 0 for r in vals),
            "borrow_negative": sum(r["borrow_saved"] < 0 for r in vals),
        }
    out.update(
        real_borrower_pcs=results["on"]["owner_sites"],
        prefixes=results["on"]["prefixes"],
        total_borrowers=results["on"]["total_retired_borrowers"],
        body_borrowers=results["on"]["body_borrowers"],
        whole={v: results[v]["whole"] for v in labels},
    )
    if root.name == "h264-dct":
        out["counts"] = {v: results[v]["sign_calls"] for v in labels}
    (root / "summary.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out))


if __name__ == "__main__":
    analyze()
