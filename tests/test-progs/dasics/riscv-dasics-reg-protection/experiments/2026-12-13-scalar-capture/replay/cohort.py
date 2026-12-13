# SPDX-License-Identifier: BSD-3-Clause
"""Track the original chroma cohort without reselecting on treatment."""

import csv
import gzip
import json
import re
import statistics as st
import sys
from collections import (
    Counter,
    defaultdict,
)
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from compare import (
    HERE,
    MODES,
    OLD,
    cycles,
    export,
    measured,
    rows,
)

SELECT = {
    159: 0xB762C,
    180: 0xB751C,
    184: 0xB752C,
    191: 0xB7548,
    192: 0xB754C,
    193: 0xB754E,
    194: 0xB7550,
    195: 0xB7552,
    196: 0xB7554,
    197: 0xB7556,
    239: 0xB75CC,
    240: 0xB75CE,
    242: 0xB75D4,
    245: 0xB75DC,
}
HISTORY = {int(x["call"]): x for x in rows(OLD / "chroma_add.csv")}
FOCUS = {c for c, x in HISTORY.items() if x["capture_saved_arch"] == "18"}
SLOW = {int(x["call"]) for x in rows(OLD / "chroma_34.csv")}
assert len(FOCUS) == 228 and len(SLOW) == 168 and SLOW <= FOCUS
assert len(HISTORY) == 254


def read_trace(d, save_sns, owners, wbset):
    capture, release, issue = {}, {}, {}
    saved = {}
    actual = {}
    last = None
    with gzip.open(d / "events.gz", "rb") as f:
        for line in f:
            if b"PRF save-capture " in line:
                sn = int(line.split(b"sn=")[1].split()[0])
                if sn in save_sns:
                    assert sn not in capture
                    capture[sn] = cycles(line.split(b":", 1)[0])
            elif b"PRF borrow-release " in line:
                m = re.search(
                    rb"save=(\d+) owner=(\d+) operands_ready=(\d+)", line
                )
                sn, o, ready = map(int, m.groups())
                if o in owners:
                    assert o not in release and owners[o] == sn
                    release[o] = (cycles(line.split(b":", 1)[0]), ready)
            elif b"PRF borrow-issue " in line:
                o = int(line.split(b"owner=")[1].split()[0])
                if o in owners:
                    assert o not in issue
                    issue[o] = cycles(line.split(b":", 1)[0])
            elif b"PRF save-retire " in line:
                sn = int(line.split(b"sn=")[1].split()[0])
                if sn in save_sns:
                    saved[sn] = cycles(line.split(b":", 1)[0])
            elif b"Sending instructions to commit, [sn:" in line:
                last = int(line.split(b"[sn:")[1].split(b"]")[0])
            elif last in wbset and b"Setting Destination Register " in line:
                m = re.search(rb"Register (\d+) \(integer\)", line)
                if m:
                    actual[last] = (
                        cycles(line.split(b":", 1)[0]),
                        "G" + m[1].decode(),
                    )
    return capture, release, issue, saved, actual


def parse(mode):
    d = HERE / mode / "chroma/m5out"
    meta, windows = measured("chroma", mode)
    marker = defaultdict(dict)
    saves = {}
    for x in rows(d / "committed.csv"):
        sn = int(x["sn"])
        if x["kind"] == "marker":
            marker[x["label"]][sn] = cycles(x["tick"])
        elif x["kind"] == "SAVE":
            owner = int(x["owner"])
            assert owner == sn + 1
            saves[owner] = (
                sn,
                cycles(x["tick"]),
                x["bank"] + x["arch"],
                "G" + x["phys"] if x["bank"] == "G" else "F" + x["phys"],
            )
    assert len(marker["body"]) == len(marker["return_gate"]) == 256
    seqs = []
    selected = {}
    snset = set()
    body = {}
    end = {}
    call = 0
    seq = None
    for r in rows(d / "path.csv"):
        if r["kind"] in ("S", "L"):
            continue
        sn = int(r["sn"])
        pc = int(r["pc"], 16)
        if sn in marker["body"]:
            assert seq is None
            call += 1
            seq = []
            body[call] = int(r["ordinal"])
        if sn in marker["return_gate"]:
            assert seq is not None and int(r["ordinal"]) - body[call] == len(
                seq
            )
            end[call] = cycles(r["tick"])
            seqs.append(tuple(seq))
            seq = None
        if seq is None:
            continue
        pos = int(r["ordinal"]) - body[call]
        assert pos == len(seq), (mode, call, pos, len(seq))
        seq.append((pc, int(r["upc"]), r["op"]))
        if call not in FOCUS or pos not in SELECT:
            continue
        if pos <= 197:
            assert pc == SELECT[pos], (mode, call, pos, pc)
        selected[call, pos] = r
        snset.add(sn)
        if sn in saves:
            snset.add(saves[sn][0])
    assert len(seqs) == 256 and seq is None
    assert all(len(s) == 1884 for s in seqs)
    assert all(
        seq[193][:1] == (0xB754E,)
        and [j for j, code in enumerate(seq[:194]) if code[0] == 0xB754E]
        == [82, 193]
        for i, seq in enumerate(seqs, 1)
        if i in FOCUS
    )
    rename, wb = {}, {}
    for r in rows(d / "timeline.csv"):
        sn = int(r["sn"])
        if sn not in snset:
            continue
        table = wb if r["stage"] == "W" else rename
        assert sn not in table
        table[sn] = cycles(r["tick"])
    owners = {sn: saves[sn][0] for sn in snset if sn in saves}
    capture, release, issue, saved, ready = read_trace(
        d, set(owners.values()), owners, wb
    )
    samples = {}
    for (i, pos), r in selected.items():
        sn = int(r["sn"])
        assert sn in wb and sn in rename, (mode, i, pos, sn, r)
        start = windows[i - 1]["start"]
        t = cycles(r["tick"])
        assert (
            rename[sn]
            == cycles(r["rename"])
            <= cycles(r["issue"])
            <= wb[sn]
            <= t
        )
        dest = r["dst"].strip()
        if sn in ready:
            assert ready[sn] == (wb[sn], dest)
        info = dict(
            call=i,
            mode=mode,
            offset=pos,
            pc=r["pc"],
            op=r["op"],
            ordinal=int(r["ordinal"]),
            digest=r["digest"],
            sn=sn,
            src=r["src"].strip(),
            dst=dest,
            rename=rename[sn] - start,
            issue=cycles(r["issue"]) - start,
            wb=wb[sn] - start,
            retire=t - start,
            body_return=end[i] - start,
            gate=windows[i - 1]["gate"],
            outside=windows[i - 1]["outside"],
            period=windows[i - 1]["period"],
            save_arch="ordinary",
            save_sn=None,
            inject=None,
            capture=None,
            permit=None,
            ready_at_permit=None,
            save_retire=None,
            issue_minus_save=None,
            wb_minus_save=None,
            ready_trace=int(sn in ready),
        )
        if sn in saves:
            s, stop, arch, phys = saves[sn]
            assert int(r["save"]) == s and phys == dest and r["kind"] == "B"
            assert saved[s] == stop
            permit, ok = release[sn]
            assert (
                rename[s]
                <= capture[s]
                <= permit
                <= issue[sn]
                == cycles(r["issue"])
            )
            if mode == "retire" or (mode == "s0" and arch != "G8"):
                assert permit >= stop
            info.update(
                save_arch=arch,
                save_sn=s,
                inject=rename[s] - start,
                capture=capture[s] - start,
                permit=permit - start,
                ready_at_permit=ok,
                save_retire=stop - start,
                issue_minus_save=issue[sn] - stop,
                wb_minus_save=wb[sn] - stop,
            )
        else:
            assert r["kind"] == "G" and int(r["save"]) == 0
        samples[i, pos] = info
    for c in FOCUS:
        target = samples[c, 193]
        assert target["op"] == "c_add"
        assert samples[c, 192]["dst"] in target["src"].split()
        assert target["dst"] in samples[c, 194]["src"].split()
        assert samples[c, 194]["dst"] in samples[c, 196]["src"].split()
        assert samples[c, 195]["dst"] in samples[c, 196]["src"].split()
        if mode in ("retire", "s0"):
            assert (
                target["ordinal"] == int(HISTORY[c]["ordinal"])
                and target["save_arch"] == "G18"
            )
            assert target["issue_minus_save"] == 1
        if mode in ("sw", "off"):
            assert target["save_arch"] == "ordinary"
    print(
        mode,
        "verified",
        len(seqs),
        "bodies,",
        sum(len(s) for s in seqs),
        "ops",
        len(samples),
        "landmarks",
        flush=True,
    )
    return seqs, samples, windows, meta


def stat(values):
    n = len(values)
    return dict(
        n=n,
        mean=st.mean(values),
        median=st.median(values),
        minimum=min(values),
        maximum=max(values),
        total=sum(values),
        sooner=sum(x > 0 for x in values),
        same=values.count(0),
        later=sum(x < 0 for x in values),
    )


def summarize(results, out):
    paths, samples, windows, meta = (
        dict(zip(MODES, x)) for x in zip(*results)
    )
    for m in MODES:
        assert paths[m] == paths["s0"], m
    for i in FOCUS:
        for pos in SELECT:
            for m in ("retire", "off", "all"):
                r = samples[m][i, pos]
                b = samples["s0"][i, pos]
                assert (r["ordinal"], r["digest"]) == (
                    b["ordinal"],
                    b["digest"],
                )
        assert samples["retire"][i, 193]["gate"] - samples["s0"][i, 193][
            "gate"
        ] == int(HISTORY[i]["gate_saved"])
    groups = {
        "original228": FOCUS,
        "prior_slow_168": SLOW,
        "other_60": FOCUS - SLOW,
        "outside_28": set(range(1, 257)) - FOCUS,
        "all256": set(range(1, 257)),
    }
    detail = []
    summary = []
    times = []
    intervals = []
    control = []
    for m in MODES:
        subset = [samples[m][i, 193] for i in sorted(FOCUS)]
        counts = Counter(r["save_arch"] for r in subset)
        print(
            m,
            counts,
            "before own SAVE retirement",
            sum(
                r["issue_minus_save"] is not None and r["issue_minus_save"] < 0
                for r in subset
            ),
        )
        for group, ids in groups.items():
            if group in ("original228", "prior_slow_168", "other_60"):
                for pos in SELECT:
                    for field in ("rename", "issue", "wb", "retire"):
                        val = [
                            samples[m][i, pos][field]
                            - samples["all"][i, pos][field]
                            for i in sorted(ids)
                        ]
                        times.append(
                            dict(
                                group=group,
                                baseline=m,
                                offset=pos,
                                PC=hex(SELECT[pos]),
                                event=field,
                                **stat(val),
                            )
                        )
            for field in ("gate", "outside", "period"):
                val = [
                    windows[m][i - 1][field] - windows["all"][i - 1][field]
                    for i in sorted(ids)
                ]
                intervals.append(
                    dict(group=group, baseline=m, field=field, **stat(val))
                )
                if field == "period" and group == "all256":
                    assert sum(val) == meta[m]["roi"] - meta["all"]["roi"]
        summary.append(
            dict(
                mode=m,
                n=len(subset),
                s2=counts["G18"],
                ordinary=counts["ordinary"],
                other_borrowed=len(subset)
                - counts["G18"]
                - counts["ordinary"],
                before_save=sum(
                    r["issue_minus_save"] is not None
                    and r["issue_minus_save"] < 0
                    for r in subset
                ),
                wb_before_save=sum(
                    r["wb_minus_save"] is not None and r["wb_minus_save"] < 0
                    for r in subset
                ),
                **{
                    "mean_" + k: st.mean(x[k] for x in subset)
                    for k in (
                        "rename",
                        "issue",
                        "wb",
                        "retire",
                        "body_return",
                        "gate",
                    )
                },
                gate_total=sum(x["gate"] for x in subset),
            )
        )
    for i in sorted(FOCUS):
        final = samples["all"][i, 193]
        row = dict(
            call=i,
            prior34=int(i in SLOW),
            all_source=final["save_arch"],
            all_target_sn=final["sn"],
            all_save_sn=final["save_sn"],
        )
        for m in MODES:
            x = samples[m][i, 193]
            for k in ("issue", "wb", "retire", "gate"):
                row[m + "_" + k] = x[k]
        for m in MODES[:-1]:
            x = samples[m][i, 193]
            for k in ("issue", "wb", "retire", "gate", "outside", "period"):
                row[k + "_saved_vs_" + m] = x[k] - final[k]
        for m in ("s0", "all"):
            x = samples[m][i, 193]
            for k in (
                "rename",
                "capture",
                "permit",
                "save_retire",
                "ready_at_permit",
                "issue_minus_save",
                "wb_minus_save",
            ):
                row[m + "_" + k] = x[k]
            for pos in (
                159,
                180,
                184,
                191,
                192,
                194,
                195,
                196,
                197,
                239,
                240,
                242,
                245,
            ):
                for k in ("issue", "wb", "retire"):
                    row[m + "_" + str(pos) + "_" + k] = samples[m][i, pos][k]
        detail.append(row)
    for group, ids in groups.items():
        print(
            group,
            "gate vs s0",
            stat(
                [
                    windows["s0"][i - 1]["gate"]
                    - windows["all"][i - 1]["gate"]
                    for i in ids
                ]
            ),
        )
    for r in times:
        if (
            r["group"] == "original228"
            and r["baseline"] == "s0"
            and (r["event"] == "issue" or r["offset"] == 193)
        ):
            print(r)
    export(out / "paired228.csv", detail)
    export(out / "five_modes.csv", summary)
    export(out / "milestones.csv", times)
    export(out / "intervals.csv", intervals)
    export(
        out / "instructions.csv",
        [
            samples[m][i, pos]
            for i in sorted(FOCUS)
            for m in MODES
            for pos in SELECT
        ],
    )
    print(
        "All 256 bodies, all five schemes match the complete retired guest PC/op sequence."
    )


if __name__ == "__main__":
    assert __debug__
    out = HERE / sys.argv[1]
    with ProcessPoolExecutor(5) as pool:
        results = list(pool.map(parse, MODES))
    out.mkdir(exist_ok=False)
    summarize(results, out)
