# SPDX-License-Identifier: BSD-3-Clause
"""Resolve gate/guest retirement intervals in the existing natural H264 calls."""

import csv
import json
import re
import sys
from bisect import (
    bisect_left,
    bisect_right,
)
from collections import (
    Counter,
    defaultdict,
)
from pathlib import Path
from statistics import (
    mean,
    median,
)

root = Path(sys.argv[1]).resolve().parent


def loadcsv(p):
    with p.open() as f:
        return list(csv.DictReader(f))


def symtab(elf):
    import elftools.elf.elffile

    with elf.open("rb") as f:
        st = elftools.elf.elffile.ELFFile(f).get_section_by_name(".symtab")
        return {
            s.name: int(s["st_value"]) for s in st.iter_symbols() if s.name
        }


def sample(values):
    return dict(
        n=len(values),
        sum=sum(values),
        mean=mean(values),
        median=median(values),
        min=min(values),
        max=max(values),
    )


def analyze(name, body):
    d = root / name
    sym = symtab(d / "guest/hw.elf")
    markers = {
        "call": sym["gate_call"],
        "entry": sym[body],
        "ret_gate": sym["gate_return"],
        "ret": sym["gate_ret"],
    }
    if name == "h264-dct":
        markers.update(sign=sym["b_h264_sign"])
    pair = loadcsv(d / "paired-calls.csv")
    data = {}
    result = {}
    for mode in ("off", "on"):
        path = d / mode
        origins = loadcsv(path / "windows.csv")
        points = {k: [] for k in markers}
        bypc = {v: k for k, v in markers.items()}
        for line in (path / "m5out/retire.log").open():
            m = re.search(r"^(\d+):.*retired pc=(0x[0-9a-f]+)", line)
            if m and (p := int(m[2], 16)) in bypc:
                points[bypc[p]].append(int(m[1]))
        assert all(
            len(v) == len(origins) for k, v in points.items() if k != "sign"
        )
        cur = []
        for i, w in enumerate(origins):
            start, end = int(w["start_tick"]), int(w["end_tick"])
            entry, ret_gate = points["entry"][i], points["ret_gate"][i]
            v = dict(
                start=start,
                call=points["call"][i],
                entry=entry,
                ret_gate=ret_gate,
                ret=points["ret"][i],
                end=end,
            )
            if "sign" in points:
                p = points["sign"]
                l, r = bisect_left(p, entry), bisect_right(p, ret_gate)
                assert l < r
                v.update(first_sign=p[l], last_sign=p[r - 1], sign_count=r - l)
            assert start <= v["call"] <= entry <= ret_gate <= v["ret"] <= end
            cur.append(v)
        data[mode] = cur
    intervals = {
        "gate_setup": ("start", "call"),
        "transfer_entry": ("call", "entry"),
        "body_and_return": ("entry", "ret_gate"),
        "after_return_gate": ("ret_gate", "ret"),
        "caller_entry": ("ret", "end"),
    }
    if "sign" in markers:
        detailed = {
            "body_to_first_sign": ("entry", "first_sign"),
            "between_signs": ("first_sign", "last_sign"),
            "after_last_sign": ("last_sign", "ret_gate"),
        }
    else:
        detailed = {}
    rows = []
    events = loadcsv(d / "on/m5out/prefix-events.csv")
    loans = [
        r for r in events if r["stage"] == "retire" and r["kind"] == "SAVE"
    ]
    reloads = [
        r for r in events if r["stage"] == "retire" and r["kind"] == "LOAD"
    ]
    starts = [x["start"] for x in data["on"]]
    ends = [x["end"] for x in data["on"]]

    def window(t):
        k = bisect_right(starts, t) - 1
        return k if k >= 0 and t <= ends[k] else None

    loaned = defaultdict(list)
    for r in loans:
        loaned[window(int(r["tick"]))].append(r)
    assert None not in loaned
    inj = {
        int(r["sn"]): int(r["tick"]) for r in events if r["stage"] == "inject"
    }
    stages = defaultdict(Counter)
    for r in events:
        t = int(r["tick"])
        idx = window(t)
        if idx is None:
            phase = "outside"
        else:
            v = data["on"][idx]
            phase = next(
                (k for k, (a, b) in intervals.items() if v[a] <= t <= v[b]),
                "boundary",
            )
        stages[r["kind"] + "_" + r["stage"]][phase] += 1
    groups = defaultdict(list)
    for i, base in enumerate(pair):
        off, on = data["off"][i], data["on"][i]
        r = {
            "occurrence": i + 1,
            "loan_pcs": ",".join(x["pc"] for x in loaned[i]),
            "saved": int(base["borrow_saved"]),
        }
        for k, (a, b) in (intervals | detailed).items():
            r[k] = ((off[b] - off[a]) - (on[b] - on[a])) // 500
        assert sum(r[k] for k in intervals) == r["saved"]
        if detailed:
            assert off["sign_count"] == on["sign_count"]
            assert sum(r[k] for k in detailed) == r["body_and_return"]
        groups["all"].append(r)
        if loaned[i]:
            for key in [
                "triggered",
                "triggered_"
                + (
                    "faster"
                    if r["saved"] > 0
                    else "slower" if r["saved"] < 0 else "same"
                ),
                "site_" + r["loan_pcs"],
            ]:
                groups[key].append(r)
        else:
            groups["no_retired_B_loan"].append(r)
        rows.append(r)
    for g, rs in groups.items():
        result[g] = {
            k: sample([r[k] for r in rs])
            for k in ["saved", *intervals, *detailed]
        }
    # Preserve original ordering and same-arch correspondence across rounds.
    unapplied = {}
    offsets = []
    for r in sorted(
        (q for q in events if q["stage"] == "retire"),
        key=lambda q: int(q["tick"]),
    ):
        key = r["bank"], r["arch"]
        t = int(r["tick"])
        if r["kind"] == "SAVE":
            assert key not in unapplied
            unapplied[key] = (window(t), r)
        else:
            idx, save = unapplied.pop(key)
            v = data["on"][idx]
            offsets.append(
                dict(
                    arch=key[1],
                    loan=idx + 1,
                    owner_pc=r["pc"],
                    rel_end=(t - v["end"]) // 500,
                    inject_rel_end=(inj[int(r["sn"])] - v["end"]) // 500,
                    inject_to_retire=(t - inj[int(r["sn"])]) // 500,
                )
            )
    assert not unapplied
    report = {
        "intervals": intervals,
        "body_subintervals": detailed,
        "groups": result,
        "prefix_stages": dict(stages),
        "reload_after_window": sample([x["rel_end"] for x in offsets]),
        "reload_injection_vs_end": sample(
            [x["inject_rel_end"] for x in offsets]
        ),
        "save_inject_to_retire": sample(
            [(int(x["tick"]) - inj[int(x["sn"])]) // 500 for x in loans]
        ),
    }
    (d / "phases.json").write_text(json.dumps(report, indent=2) + "\n")
    for out, rs in [
        ("window-phases.csv", rows),
        ("reload-timeline.csv", offsets),
    ]:
        with (d / out).open("w") as f:
            w = csv.DictWriter(f, fieldnames=list(rs[0]))
            w.writeheader()
            w.writerows(rs)
    print(
        name,
        [
            (
                g,
                len(rs),
                {
                    k: sum(r[k] for r in rs)
                    for k in ["saved", *intervals, *detailed]
                },
            )
            for g, rs in groups.items()
        ],
    )
    print(
        "prefix",
        report["prefix_stages"],
        "reload",
        report["reload_after_window"],
        "inject",
        report["reload_injection_vs_end"],
    )


if __name__ == "__main__":
    name = Path(sys.argv[1]).resolve().name
    analyze(name, {"h264-dct": "b_h264_dct", "h264-dist": "b_h264_dist"}[name])
