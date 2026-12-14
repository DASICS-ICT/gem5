# SPDX-License-Identifier: BSD-3-Clause
"""Pair the historical chroma cohort across release, wait and budget settings.

Use --check-archive for a read-only validation against the previous five
independent runs. Default input is the sibling primary directory. The
current cohort is selected only by historical call number and retired
in-body guest position. A normal destination or a new lender is valid.
"""

import argparse
import csv
import gzip
import hashlib
import json
import re
from collections import (
    Counter,
    defaultdict,
)
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import (
    mean,
    median,
)

HERE = Path(__file__).resolve().parent
BATCH = HERE.parent
REG = BATCH.parents[2]
ARCHIVE = REG / "experiments/2026-12-13-scalar-capture"
PREVIOUS = BATCH.parent / "20261213-scalar-five-way-01"
HISTORICAL = ("sw", "off", "retire", "s0", "all")
PAIRS = ("02", "03", "0U", "12", "13", "1U")
MODES = ("OFF",) + tuple(m + p for m in "RC" for p in PAIRS)
N = 256
TARGET = 193
PC = "0xb754e"
STAGES = ("rename", "issue", "wb", "retire")
WINDOWS = ("gate", "outside", "period")
OFFSETS = (
    159,
    180,
    184,
    191,
    192,
    193,
    194,
    195,
    196,
    197,
    239,
    240,
    242,
    245,
)
LINKS = (
    (159, 180),
    (180, 192),
    (192, 193),
    (193, 194),
    (194, 196),
    (195, 196),
    (196, 197),
    (239, 240),
)


def read(path):
    with path.open(newline="") as stream:
        yield from csv.DictReader(stream)


def export(path, rows):
    assert rows, path
    with path.open("x", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=rows[0], lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(rows)


def cycles(tick):
    q, remainder = divmod(int(tick), 500)
    assert not remainder, tick
    return q


def fixed_calls():
    rows = list(read(ARCHIVE / "profile/chroma_add.csv"))
    assert len(rows) == len({r["call"] for r in rows}) == 254
    cohort = {int(r["call"]) for r in rows if r["capture_saved_arch"] == "18"}
    old = list(read(ARCHIVE / "chroma/paired228.csv"))
    assert len(cohort) == len(old) == 228
    assert cohort == {int(r["call"]) for r in old}
    slow = {int(r["call"]) for r in old if int(r["prior34"])}
    assert len(slow) == 168 and slow < cohort
    return sorted(cohort), slow


CALLS, SLOW = fixed_calls()
SELECT = {(c, j) for c in CALLS for j in OFFSETS}


def markers_and_windows(case, mode):
    assert (case / "exit-code").read_text().strip() == "0"
    verified = json.loads((case / "verified.json").read_text())
    assert verified["version"] == mode and verified["workload"] == "chroma"
    assert verified["calls"] == N and verified["qemu_matches"] == 1
    saved, owners = {}, {}
    markers = defaultdict(list)
    for row in read(case / "m5out/committed.csv"):
        key, sn = row["kind"], row["sn"]
        if key == "marker":
            markers[row["label"]].append((sn, cycles(row["tick"])))
        elif key == "SAVE":
            assert sn not in saved and int(sn) + 1 == int(row["owner"])
            saved[sn] = row
        elif key == "borrower":
            assert sn not in owners
            owners[sn] = row
    assert len(saved) == verified["retired_save"]
    assert len(owners) == verified["retired_borrower"]
    assert all(
        len(markers[k]) == N for k in ("start", "body", "return_gate", "end")
    )
    windows = {}
    for c, w in enumerate(read(case / "windows.csv"), 1):
        assert int(w["call"]) == c
        start, body, ret, end = (
            markers[k][c - 1][1]
            for k in ("start", "body", "return_gate", "end")
        )
        following = (
            markers["start"][c][1] if c < N else cycles(verified["exit_tick"])
        )
        assert start <= body <= ret <= end <= following
        assert start == cycles(w["start_tick"]) and end == cycles(
            w["end_tick"]
        )
        assert end - start == int(w["window_cycles"])
        windows[c] = dict(
            mode=mode,
            call=c,
            selected=int(c in CALLS),
            start=start,
            entry=body - start,
            body=ret - body,
            body_return=ret - start,
            tail=end - ret,
            gate=end - start,
            outside=following - end,
            period=following - start,
        )
    assert len(windows) == N
    for field, key in (
        ("gate", "window_cycles"),
        ("outside", "outside_windows_cycles"),
        ("period", "full_cycles"),
    ):
        assert sum(r[field] for r in windows.values()) == verified[key]
    return markers, windows, saved, owners


def select_guest(d, markers, windows):
    starts = {sn: i for i, (sn, _) in enumerate(markers["body"], 1)}
    selected, wanted = {}, {}
    call = 0
    active = False
    # A synthetic prefix has its owner's PC, so never count it as a guest.
    with (d / "path.csv").open(newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader)
        assert (
            header
            == "tick sn pc kind owner save restore ordinal digest rename issue upc op src dst".split()
        )
        for row in reader:
            sn, pc, kind = row[1:4]
            if kind in ("S", "L"):
                continue
            if sn in starts:
                call += 1
                assert not active and starts[sn] == call and pc == "0xb7430"
                active = True
                signature = hashlib.sha256()
                first = int(row[7])
                pos = 0
                hits = []
            if not active:
                continue
            assert int(row[7]) == first + pos
            if sn == markers["return_gate"][call - 1][0]:
                assert pos == 1884, (call, pos)
                if call in CALLS:
                    assert hits[:2] == [82, TARGET]
                windows[call].update(
                    guest_count=pos, path_sha256=signature.hexdigest()
                )
                active = False
                continue
            if pc == PC:
                hits.append(pos)
            signature.update(f"{pc},{row[11]},{row[12]}\n".encode())
            key = (call, pos)
            if key in SELECT:
                assert sn not in wanted and key not in selected
                selected[key] = dict(zip(header, row))
                wanted[sn] = pc
                if kind == "B":
                    wanted[row[5]] = pc
            pos += 1
    assert not active and call == N and selected.keys() == SELECT
    stages = {}
    with (d / "timeline.csv").open(newline="") as stream:
        reader = csv.reader(stream)
        assert next(reader) == ["tick", "stage", "sn", "pc", "owner", "s0"]
        for tick, stage, sn, pc, _, _ in reader:
            if sn in wanted:
                assert stage in ("R", "W") and pc == wanted[sn]
                assert (sn, stage) not in stages
                stages[sn, stage] = cycles(tick)
    return selected, stages


def trace_events(d, targets):
    # Only needed for archive validation. The measurement model records
    # uninterrupted events independently of the sampled debug flags.
    events = defaultdict(dict)
    if not targets:
        return events
    fields = re.compile(rb"(\w+)=(\d+)")
    with gzip.open(d / "events.gz", "rb") as trace:
        for line in trace:
            if b" PRF " not in line:
                continue
            head, suffix = line.split(b" PRF ", 1)
            name = suffix.split(b" ", 1)[0]
            event = {
                b"save-capture": "charge",
                b"borrow-release": "permit",
                b"borrow-issue": "issue",
                b"save-retire": "retire",
            }.get(name)
            if not event:
                continue
            values = {
                k.decode(): v.decode() for k, v in fields.findall(suffix)
            }
            if event == "issue":
                sn = str(int(values["owner"]) - 1)
            elif event == "permit":
                sn = values["save"]
            else:
                sn = values["sn"]
            if sn in targets:
                assert event not in events[sn]
                events[sn][event] = cycles(head.split(b":", 1)[0])
                if event == "permit":
                    assert targets[sn] == values["owner"]
                    events[sn]["operands_ready"] = int(
                        values["operands_ready"]
                    )
    return events


def xk_events(case, mode, targets, selected):
    events = defaultdict(dict)
    requests = {r["sn"]: Counter() for r in selected.values()}
    tag = "C0U" if mode == "OFF" else mode
    point = "capture" if tag[0] == "C" else "retire"
    limit = "unlimited" if tag[2] == "U" else tag[2]
    with (case / "xk.csv").open(newline="") as stream:
        assert stream.readline().strip() == (
            f"# release={point} x={tag[1]} k={limit} enabled={int(mode != 'OFF')}"
        )
        for r in csv.DictReader(stream):
            sn, event = r["save"], r["event"]
            owner = r["owner"]
            if owner in requests and event in ("wait", "deny", "ordinary"):
                requests[owner][event] += 1
            if sn not in targets or event not in (
                "reserve",
                "charge",
                "ready",
                "permit",
                "issue",
                "retire",
                "wb",
                "owner_commit",
            ):
                continue
            assert event not in events[sn], (mode, sn, event)
            assert r["tid"] == "0" and owner == targets[sn]
            e = events[sn]
            e[event] = cycles(r["tick"])
            if event in ("reserve", "charge"):
                for k in ("bank", "arch", "gen", "phys"):
                    assert e.setdefault(k, r[k]) == r[k]
            if event == "charge":
                e["charge_rank"] = int(r["c"])
            elif event == "permit":
                e["operands_ready"] = int(r["aux"])
            elif event == "ready":
                assert int(r["aux"]) == int(mode.startswith("R"))
    return events, requests


def measure(inputs):
    root, mode, previous = inputs
    case = root / mode / "chroma"
    d = case / "m5out"
    markers, windows, saves, owners = markers_and_windows(case, mode)
    selected, stages = select_guest(d, markers, windows)
    borrowed = {
        r["save"]: r["sn"] for r in selected.values() if r["kind"] == "B"
    }
    if previous:
        events, requests = trace_events(d, borrowed), defaultdict(Counter)
    else:
        events, requests = xk_events(case, mode, borrowed, selected)
    measured = {}
    for (c, pos), r in selected.items():
        w = windows[c]
        sn = r["sn"]
        origin = w["start"]
        rn = cycles(r["rename"])
        issue = cycles(r["issue"])
        wb = stages[sn, "W"]
        stop = cycles(r["tick"])
        assert stages[sn, "R"] == rn <= issue < wb <= stop
        assert w["entry"] <= stop - origin <= w["body_return"]
        reg = r["dst"].strip()
        record = dict(
            mode=mode,
            call=c,
            prior34=int(c in SLOW),
            offset=pos,
            pc=r["pc"],
            op=r["op"],
            ordinal=r["ordinal"],
            digest=r["digest"],
            sn=sn,
            src=r["src"].strip(),
            dst=reg,
            rename=rn - origin,
            issue=issue - origin,
            wb=wb - origin,
            retire=stop - origin,
            body_return=w["body_return"],
            gate=w["gate"],
            outside=w["outside"],
            period=w["period"],
            save_arch="ordinary",
            save_sn=None,
            inject=None,
            capture=None,
            permit=None,
            ready_at_permit=None,
            save_retire=None,
            issue_minus_save=None,
            wb_minus_save=None,
            charge_rank=None,
            ready=None,
            ordinary_after_wait=requests[sn]["ordinary"],
            wait_events=requests[sn]["wait"],
            deny_events=requests[sn]["deny"],
        )
        if r["kind"] == "B":
            s = r["save"]
            save, owner, e = saves[s], owners[sn], events[s]
            assert save["owner"] == sn and save["bank"] == owner["bank"] == "G"
            assert save["phys"] == owner["phys"] == reg[1:]
            assert owner["pc"] == save["pc"] == r["pc"]
            if pos == TARGET:
                assert owner["arch"] == "12"
            inject = stages[s, "R"]
            s_ret = cycles(save["tick"])
            assert e["retire"] == s_ret <= stop and inject <= rn
            assert inject <= e["charge"] <= e["permit"] <= issue == e["issue"]
            assert e["operands_ready"] in (0, 1)
            if not previous:
                assert e["reserve"] == inject and e["wb"] == wb
                assert e["owner_commit"] == stop
                assert all(e[k] == save[k] for k in ("bank", "arch", "phys"))
                assert e["ready"] == (
                    s_ret + 1 if mode.startswith("R") else e["charge"]
                )
                assert e["ready"] <= e["permit"]
                record["ready"] = e["ready"] - origin
                record["charge_rank"] = e["charge_rank"]
            record.update(
                save_arch=save["bank"] + save["arch"],
                save_sn=s,
                inject=inject - origin,
                capture=e["charge"] - origin,
                permit=e["permit"] - origin,
                ready_at_permit=e["operands_ready"],
                save_retire=s_ret - origin,
                issue_minus_save=issue - s_ret,
                wb_minus_save=wb - s_ret,
            )
        else:
            assert r["kind"] == "G" and r["save"] == "0" and sn not in owners
        measured[c, pos] = record
    for c in CALLS:
        target = measured[c, TARGET]
        assert target["pc"] == PC and target["op"] == "c_add"
        for p, u in LINKS:
            dep, user = measured[c, p], measured[c, u]
            assert dep["dst"] in user["src"].split()
            assert dep["wb"] <= user["issue"]
    print(
        f"{mode}: 256 bodies, 228 historical targets, {len(borrowed)} borrowed landmarks",
        flush=True,
    )
    return windows, measured


def verify(runs, previous):
    control = "off" if previous else "OFF"
    windows, reference = runs[control]
    for mode, (win, data) in runs.items():
        for c in range(1, N + 1):
            assert win[c]["path_sha256"] == windows[c]["path_sha256"], (
                mode,
                c,
            )
        for key, row in data.items():
            for field in ("pc", "op"):
                assert row[field] == reference[key][field]
            if mode != "sw":
                assert row["ordinal"] == reference[key]["ordinal"]
                assert row["digest"] == reference[key]["digest"]
        if mode in ("sw", "off", "OFF"):
            assert all(r["save_arch"] == "ordinary" for r in data.values())
        if previous or mode in ("C0U", "OFF"):
            expected = {"C0U": "all", "OFF": "off"}.get(mode, mode)
            old = list(
                read(ARCHIVE / "chroma" / f"instructions-{expected}.csv")
            )
            assert len(old) == len(data)
            # Configuration-equivalent source and timings must reproduce.
            # Physical tags are local to the run and are not pairing keys.
            for r in old:
                key = int(r["call"]), int(r["offset"])
                for k in (
                    "pc",
                    "op",
                    "ordinal",
                    "digest",
                    "save_arch",
                    "rename",
                    "issue",
                    "wb",
                    "retire",
                    "gate",
                    "outside",
                    "period",
                    "capture",
                    "permit",
                    "save_retire",
                ):
                    val = data[key][k]
                    assert ("" if val is None else str(val)) == r[k], (
                        mode,
                        key,
                        k,
                        r[k],
                        val,
                    )
    if previous:
        print(
            "Historical five-mode replay agrees with all 15,960 archived landmarks."
        )
    else:
        print("C0U and OFF reproduce the original 228 x 14 control timings.")


def totals(windows):
    return {k: sum(r[k] for r in windows.values()) for k in WINDOWS}


def target_records(measured):
    return [measured[c, TARGET] for c in CALLS]


def summary(mode, windows, measured):
    rows = target_records(measured)
    sources = Counter(r["save_arch"] for r in rows)
    borrowed = [r for r in rows if r["save_arch"] != "ordinary"]
    assert len(rows) == 228
    result = dict(
        mode=mode,
        n=len(rows),
        s2=sources["G18"],
        ordinary=sources["ordinary"],
        other_borrowed=len(borrowed) - sources["G18"],
        wait_hit=sum(bool(x["ordinary_after_wait"]) for x in rows),
        budget_denied=sum(bool(x["deny_events"]) for x in rows),
        early_issue=sum(r["issue_minus_save"] < 0 for r in borrowed),
        early_wb=sum(r["wb_minus_save"] < 0 for r in borrowed),
        permit_at_charge=sum(r["permit"] == r["capture"] for r in borrowed),
        ready_operands=sum(r["ready_at_permit"] for r in borrowed),
        before_parent_ready=sum(
            r["permit"] < measured[r["call"], 192]["wb"] for r in borrowed
        ),
        issue_at_parent_wb=sum(
            r["issue"] == measured[r["call"], 192]["wb"] for r in rows
        ),
    )
    for k in STAGES + ("gate",):
        result[f"mean_{k}"] = mean(r[k] for r in rows)
    result["gate228"] = sum(r["gate"] for r in rows)
    result.update(totals(windows))
    return result


def contrasts():
    for p in PAIRS:
        yield "release", "R" + p, "C" + p
    for mode in ("R", "C"):
        for k in ("2", "3", "U"):
            yield "x", mode + "0" + k, mode + "1" + k
        for x in "01":
            for old, new in (("2", "3"), ("3", "U")):
                yield "K", mode + x + old, mode + x + new
    for mode in MODES[1:]:
        yield "off", "OFF", mode


def describe(values):
    return dict(
        n=len(values),
        total=sum(values),
        mean=mean(values),
        median=median(values),
        minimum=min(values),
        maximum=max(values),
        earlier=sum(v > 0 for v in values),
        equal=values.count(0),
        later=sum(v < 0 for v in values),
    )


def paired(runs, out):
    detail, intervals, changes, stages, result = [], [], [], [], []
    groups = dict(
        original228=CALLS,
        prior34=sorted(SLOW),
        remaining60=sorted(set(CALLS) - SLOW),
        outside28=sorted(set(range(1, N + 1)) - set(CALLS)),
        all256=list(range(1, N + 1)),
    )
    for factor, a, b in contrasts():
        wa, ma = runs[a]
        wb, mb = runs[b]
        tag = dict(factor=factor, baseline=a, variant=b)
        local = []
        for c in CALLS:
            first, second = ma[c, TARGET], mb[c, TARGET]
            row = dict(
                **tag,
                call=c,
                prior34=int(c in SLOW),
                baseline_source=first["save_arch"],
                variant_source=second["save_arch"],
            )
            for k in STAGES + WINDOWS:
                row[k + "_saved"] = first[k] - second[k]
            local.append(row)
        detail.extend(local)
        changed = defaultdict(list)
        for r in local:
            changed[r["baseline_source"], r["variant_source"]].append(r)
        for (old, new), items in sorted(changed.items()):
            changes.append(
                dict(
                    **tag,
                    baseline_source=old,
                    variant_source=new,
                    n=len(items),
                    issue_mean=mean(r["issue_saved"] for r in items),
                    gate_saved=sum(r["gate_saved"] for r in items),
                )
            )
        for label, calls in groups.items():
            for event in WINDOWS:
                values = [wa[c][event] - wb[c][event] for c in calls]
                intervals.append(
                    dict(**tag, group=label, event=event, **describe(values))
                )
        for j in OFFSETS:
            for event in STAGES:
                values = [ma[c, j][event] - mb[c, j][event] for c in CALLS]
                stages.append(
                    dict(**tag, offset=j, event=event, **describe(values))
                )
        summary_row = dict(**tag)
        for field in STAGES + ("gate",):
            values = [r[field + "_saved"] for r in local]
            summary_row[field + "_mean"] = mean(values)
            summary_row[field + "_earlier"] = sum(x > 0 for x in values)
        first, second = totals(wa), totals(wb)
        for field in WINDOWS:
            summary_row[field + "_saved"] = first[field] - second[field]
        summary_row["gate228"] = sum(r["gate_saved"] for r in local)
        summary_row["gate28"] = (
            summary_row["gate_saved"] - summary_row["gate228"]
        )
        assert (
            summary_row["gate_saved"] + summary_row["outside_saved"]
            == summary_row["period_saved"]
        )
        result.append(summary_row)
    export(out / "paired.csv", detail)
    export(out / "source_changes.csv", changes)
    export(out / "intervals.csv", intervals)
    export(out / "milestones.csv", stages)
    export(out / "contrasts.csv", result)
    return result


def interactions(contrasts):
    # Difference of paired effects, with positive values favoring the
    # intervention more at capture than at retirement.
    lookup = {(r["baseline"], r["variant"]): r for r in contrasts}
    rows = []
    for (a, b), r in lookup.items():
        if r["factor"] not in ("x", "K") or not a.startswith("R"):
            continue
        other = lookup["C" + a[1:], "C" + b[1:]]
        row = dict(factor=r["factor"], before=a[1:], after=b[1:])
        for k in (
            "issue_mean",
            "wb_mean",
            "retire_mean",
            "gate228",
            "gate28",
            "gate_saved",
            "outside_saved",
            "period_saved",
        ):
            row[k] = other[k] - r[k]
        rows.append(row)
    assert len(rows) == 7
    return rows


def report(out, modes, deltas, interactions):
    text = [
        "# chroma 的放行时机、等待与累计预算",
        "",
        "在历史样本中先固定 228 个调用编号，再按函数体内从零起算的偏移 193 配对。"
        "目标为第二次出现的 `0xb754e c.add`，未按新策略下是否借到 s2 筛选。"
        "每档 256 次调用的函数体均核对 1,884 条退休客体指令，内部前缀不占位置。",
        "",
        "`R` 为退休反馈放行，`C` 为转移恢复来源时放行。中间数字是整数等待周期 x，"
        "末位为整数累计预算 K，`U` 表示不限。`OFF` 为硬件禁借。所有时间单位均为周期。",
        "",
        "## 固定样本的借号去向与时间",
        "",
        "|档位|借 s2|其他借号|普通号|曾被 K 拒绝|早于对应 SAVE 写回|平均发射时刻|228 次门内合计|全部 256 次 ROI|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in modes:
        text.append(
            "|{mode}|{s2}|{other_borrowed}|{ordinary}|{budget_denied}|{early_wb}|{mean_issue:.2f}|{gate228:,}|{period:,}|".format(
                **r
            )
        )
    text += [
        "",
        "发射相对每次门入口退休。K 拒绝按目标动态指令去重，最终目标仍可能拿到普通号。"
        "只有实际借号的目标才有对应 SAVE，因此该列是计数，不用 228 作提前率分母。",
        "",
        "## 同 x、K 的放行时机对照",
        "",
        "节省为 R 减 C。发射与退休列是 228 次的平均差，其余列是合计差。"
        "前三个时间分量之和等于 ROI 节省。",
        "",
        "|x|K|228 次门内|其余 28 次门内|门外|ROI|发射提前|退休提前|门内缩短次数（228）|",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in deltas:
        if r["factor"] == "release":
            text.append(
                f"|{r['variant'][1]}|{r['variant'][2]}|{r['gate228']:+,}|{r['gate28']:+,}|"
                f"{r['outside_saved']:+,}|{r['period_saved']:+,}|{r['issue_mean']:+.2f}|"
                f"{r['retire_mean']:+.2f}|{r['gate_earlier']}|"
            )
    text += ["", "## 增加第三笔预算是否更有价值", ""]
    comparisons = {(r["baseline"], r["variant"]): r for r in deltas}
    for x in "01":
        c = comparisons[f"C{x}2", f"C{x}3"]
        r = comparisons[f"R{x}2", f"R{x}3"]
        delta = c["period_saved"] - r["period_saved"]
        assert delta == next(
            t["period_saved"]
            for t in interactions
            if t["before"] == x + "2" and t["after"] == x + "3"
        )
        text.append(
            f"- x={x} 时，K 从 2 提高至 3，C 节省 {c['period_saved']:+,} 拍，"
            f"R 节省 {r['period_saved']:+,} 拍，二者之差为 {delta:+,} 拍。"
            f"228 次门内差额分别为 {c['gate228']:+,} 和 {r['gate228']:+,} 拍。"
        )
    best = min(modes, key=lambda r: r["period"])
    off = next(r for r in modes if r["mode"] == "OFF")
    ties = "、".join(r["mode"] for r in modes if r["period"] == best["period"])
    text += [
        "",
        f"本输入的最低 ROI 为 {best['period']:,} 拍（{ties}），相对禁借节省 {off['period']-best['period']:+,} 拍。"
        "预算与放行点会一起改变后续指令的借号来源和执行次序，整窗收益不能全归给目标加法。"
        "同一输入的连续调用共享执行历史，不能作为独立重复实验。",
        "",
        "## 复核入口",
        "",
        "- [逐条目标](targets.csv)、[逐调用窗口](windows.csv)、[逐档汇总](summary.csv)。",
        "- [按方案两两配对](paired.csv)、[来源转换](source_changes.csv)、[差额总表](contrasts.csv)。",
        "- [动态位置时序](milestones.csv)、[分组周期](intervals.csv)、[交互差](interactions.csv)。",
        "- 每档 `instructions-*.csv` 保留 228 × 14 个位置。"
        "`ready` 为 IQ 许可产生，`permit` 为借用者解除等待，`issue` 为实际发射。"
        "`capture` 取成功转移恢复来源的拍数。普通目的号的 SAVE 专有列为空。"
        "`period` 延伸到下一次入口或最后一次退出。"
        "`interactions.csv` 以 C 对应的节省减 R 对应的节省，前后两列的首位为 x、末位为 K。",
    ]
    with (out / "REPORT.md").open("x") as stream:
        stream.write("\n".join(text) + "\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument(
        "--check-archive",
        action="store_true",
        help="read the earlier five raw traces and compare to the archive",
    )
    p.add_argument("--primary", type=Path, default=BATCH / "primary")
    p.add_argument("--output", type=Path, default=HERE / "results")
    args = p.parse_args()
    if not __debug__ or args.jobs < 1:
        p.error("Use positive --jobs with assertions enabled")
    if not args.check_archive and args.output.exists():
        p.error(f"Output already exists: {args.output}")
    root = PREVIOUS if args.check_archive else args.primary
    labels = HISTORICAL if args.check_archive else MODES
    with ProcessPoolExecutor(min(args.jobs, len(labels))) as pool:
        runs = dict(
            zip(
                labels,
                pool.map(
                    measure, [(root, m, args.check_archive) for m in labels]
                ),
            )
        )
    verify(runs, args.check_archive)
    if args.check_archive:
        return
    args.output.mkdir()
    summary_rows = []
    targets, windows = [], []
    for mode, (win, data) in runs.items():
        export(args.output / f"instructions-{mode}.csv", list(data.values()))
        windows.extend(win.values())
        targets.extend(target_records(data))
        summary_rows.append(summary(mode, win, data))
    export(args.output / "targets.csv", targets)
    export(args.output / "windows.csv", windows)
    export(args.output / "summary.csv", summary_rows)
    deltas = paired(runs, args.output)
    cross = interactions(deltas)
    export(args.output / "interactions.csv", cross)
    report(args.output, summary_rows, deltas, cross)
    print(
        f"Verified {len(targets)} targets and {len(windows)} windows. See {args.output/'REPORT.md'}."
    )


if __name__ == "__main__":
    main()
