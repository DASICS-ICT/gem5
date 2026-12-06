# SPDX-License-Identifier: BSD-3-Clause
import configparser
import csv
import gzip
import json
import os
import sys
from collections import Counter
from pathlib import Path

repo = Path(sys.argv[1]).resolve()
batch = Path(__file__).resolve().parent
out = batch / "bwaves"
case = repo / "tests/test-progs/spec/riscv-bwaves"
sys.path.insert(0, str(case / "protected"))
import compare
import pow_sites
import run_pair
from run_pair import spec


def layout():
    elfs = {m: out / "elfs" / f"bwaves-{m}.elf" for m in ("sw", "hw")}
    for elf in elfs.values():
        assert pow_sites.symbols(elf, ["__dasics_context_size"]) == {
            "__dasics_context_size": 512
        }
    markers, sites = pow_sites.discover_pair(elfs["sw"], elfs["hw"])
    return elfs, markers, sites


def run(label):
    mode = "sw" if label.endswith("-sw") else "hw"
    sim = (
        batch / "old-gem5.opt"
        if label.startswith("old")
        else repo / "build/RISCV_DASICS/gem5.opt"
    )
    elfs, markers, sites = layout()
    targets = compare.probe_targets(markers, sites, mode)
    reference = Path(
        os.environ.get(
            "V5_BWAVES_REFERENCE",
            batch / "references/bwaves/one-step-reference",
        )
    ).resolve()
    counts = run_pair.reference_counts(reference, 1)
    if counts["pow"] != 139392:
        raise ValueError("Unexpected one-step reference")
    expected = dict.fromkeys(targets, counts["pow"])
    expected.update(main=1, b_pow_error=0)
    for site in sites.values():
        expected[f"call_{site}"] = expected[f"resume_{site}"] = counts[site]
    directory = out / label
    plan = json.loads((case / "workload.json").read_text())["sizes"]["test"]
    runtime = (
        Path(os.environ.get("V5_SPEC_ROOT", case.parent)).resolve()
        / "tools/specdiff-runtime"
    )
    run_pair.SIMULATOR = sim
    original_execute = spec.execute

    def dispatch(command, *args):
        if label == "new-on":
            config = str(repo / "configs/spec/riscv_se_dasics_v5_full.py")
            command[command.index(config)] = str(batch / "borrow_config.py")
        return original_execute(command, *args)

    spec.execute = dispatch
    run_pair.run_one(
        mode,
        elfs[mode],
        directory,
        targets,
        expected,
        reference / "work/01",
        plan,
        runtime,
    )
    m5out = directory / "m5out"
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(m5out / "config.ini")
    cpu = cfg["system.cpu"]
    assert (
        cpu.getint("numROBEntries"),
        cpu.getint("numPhysIntRegs"),
        cpu.getint("numPhysFloatRegs"),
    ) == (96, 128, 160)
    if label.startswith("new"):
        assert cpu.getboolean("dasicsSaveProbe") == (label == "new-on")
        if label == "new-on":
            assert cpu.getint("dasicsNumBorrowCandidates") == 31
    period = cfg[cpu["clk_domain"]].getint("clock")
    assert period == 500
    stats = {
        k: spec.last_stat(m5out, k)
        for k in (compare.CYCLES, *compare.POLICY_DELTA)
    }
    assert all(v > 0 for v in stats.values())
    tally = Counter()
    with gzip.open(directory / "calls.csv.gz", "wt") as f:
        writer = csv.writer(f)
        writer.writerow(
            ("site", "occurrence", "start_tick", "end_tick", "cycles")
        )
        for site, n, start, end, cycles in compare.windows(
            m5out, targets, mode, period
        ):
            writer.writerow((site, n, start, end, cycles))
            tally[site] += cycles
    data = dict(
        window_cycles=sum(tally.values()),
        whole_program_cycles=stats[compare.CYCLES],
        call_count=sum(compare.SITE_COUNTS.values()),
        by_site_cycles=dict(tally),
        stats=stats,
    )
    spec.write_result(directory / "cycles.json", data)


def analyze(phase):
    labels = (
        ("old-sw", "old-hw")
        if phase == "old"
        else ("new-sw", "new-off", "new-on")
    )
    phase_dir = out / phase
    phase_dir.mkdir(exist_ok=True)
    import contextlib

    reports = {
        k: json.loads((out / k / "cycles.json").read_text()) for k in labels
    }
    total = sum(compare.SITE_COUNTS.values())
    with contextlib.ExitStack() as stack:
        readers = [
            csv.DictReader(
                stack.enter_context(
                    gzip.open(out / key / "calls.csv.gz", "rt")
                )
            )
            for key in labels
        ]
        dst = stack.enter_context(
            gzip.open(phase_dir / "paired-calls.csv.gz", "wt")
        )
        writer = csv.writer(dst)
        writer.writerow(["site", "occurrence", *labels])
        observed = Counter()
        for rows in zip(*readers, strict=True):
            assert len({(row["site"], row["occurrence"]) for row in rows}) == 1
            site, occurrence = rows[0]["site"], int(rows[0]["occurrence"])
            observed[site] += 1
            assert observed[site] == occurrence
            writer.writerow([site, occurrence, *[r["cycles"] for r in rows]])
    assert dict(observed) == compare.SITE_COUNTS
    base = reports[labels[0]]
    for label in labels[1:]:
        v = reports[label]
        saved = base["window_cycles"] - v["window_cycles"]
        v["window_saved_per_call"] = saved / total
        v["window_saved_pct"] = 100 * saved / base["window_cycles"]
        v["whole_saved"] = (
            base["whole_program_cycles"] - v["whole_program_cycles"]
        )
        v["whole_saved_pct"] = (
            100 * v["whole_saved"] / base["whole_program_cycles"]
        )
        delta = {
            k: base["stats"][k] - v["stats"][k] for k in compare.POLICY_DELTA
        }
        for key, per in compare.POLICY_DELTA.items():
            if label != "new-on" or key.endswith("numInsts"):
                assert delta[key] == per * total, (
                    label,
                    key,
                    delta[key],
                    per * total,
                )
        v["retired_sw_minus_hw"] = delta
    spec.write_result(phase_dir / "summary.json", reports)
    print(
        phase,
        [
            (
                k,
                r["window_cycles"] / total,
                r.get("window_saved_per_call"),
                r["whole_program_cycles"],
            )
            for k, r in reports.items()
        ],
        flush=True,
    )


def analyze_all():
    labels = ("old-sw", "old-hw", "new-sw", "new-off", "new-on")
    import contextlib

    deltas = Counter()
    total = 0
    saved_total = 0
    with contextlib.ExitStack() as stack:
        readers = [
            csv.DictReader(
                stack.enter_context(
                    gzip.open(out / key / "calls.csv.gz", "rt")
                )
            )
            for key in labels
        ]
        writer = csv.writer(
            stack.enter_context(gzip.open(out / "all-paired.csv.gz", "wt"))
        )
        writer.writerow(
            [
                "site",
                "occurrence",
                *labels,
                "old_saved",
                "new_saved",
                "new_minus_old_saved",
            ]
        )
        for rows in zip(*readers, strict=True):
            assert len({(r["site"], r["occurrence"]) for r in rows}) == 1
            times = [int(r["cycles"]) for r in rows]
            old_saved = times[0] - times[1]
            new_saved = times[2] - times[4]
            change = new_saved - old_saved
            total += 1
            saved_total += change
            deltas[change] += 1
            writer.writerow(
                [
                    rows[0]["site"],
                    rows[0]["occurrence"],
                    *times,
                    old_saved,
                    new_saved,
                    change,
                ]
            )
    assert total == sum(compare.SITE_COUNTS.values())
    delta = dict(
        calls=total,
        changed_savings=total - deltas[0],
        total_new_minus_old_saved=saved_total,
        mean_new_minus_old_saved=saved_total / total,
        histogram=dict(sorted(deltas.items())),
    )
    spec.write_result(out / "all-summary.json", delta)
    print("Cross-version paired windows", delta, flush=True)


if __name__ == "__main__":
    label = sys.argv[2]
    if label == "compare-all":
        analyze_all()
    elif label.startswith("compare-"):
        analyze(label.removeprefix("compare-"))
    else:
        run(label)
