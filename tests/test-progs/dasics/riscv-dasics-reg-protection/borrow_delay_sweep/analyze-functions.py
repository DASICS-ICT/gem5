# SPDX-License-Identifier: BSD-3-Clause
"""Compare the checked prefix and matched call windows across wait policies."""

import csv
import json
import os
from pathlib import Path

from wait_counts import wait_outcomes

ROOT = Path.cwd()
WORKLOADS = {
    "dct": "h264ref: dct_luma_16x16",
    "dist": "h264ref: find_distortion",
    "huff-program": "bzip2: Huffman, input.program (replay)",
    "huff-dryer": "bzip2: Huffman, dryer.jpg (replay)",
    "strtok": "SoPlex: strtok",
}
POLICIES = ("sw", "off", *(str(i) for i in range(9)))
DELAYS = tuple(str(i) for i in range(9))


def check(test, message):
    if not test:
        raise ValueError(message)


def load_json(p):
    return json.loads(p.read_text())


def write_csv(p, rows):
    with p.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def measure(name):
    samples = {}
    for x in POLICIES:
        case = ROOT / name / x
        obs = load_json(case / "result.json")
        needed = (
            "calls",
            "gate_sum_cycles",
            "gate_to_exit_cycles",
            "whole_cycles",
            "save_injected",
            "save_retired",
            "load_retired",
            "body_borrowers",
        )
        check(
            all(type(obs[k]) is int and obs[k] >= 0 for k in needed),
            f"{case}: missing integer data",
        )
        check(
            obs["calls"] > 0
            and 0
            < obs["gate_sum_cycles"]
            <= obs["gate_to_exit_cycles"]
            <= obs["whole_cycles"],
            f"{case}: timings",
        )
        check(
            obs["body_borrowers"]
            <= obs["save_retired"]
            <= obs["save_injected"],
            f"{case}: borrower counts",
        )
        check(obs["status"] == "PASS", f"{case}: guest failed")
        if x in ("sw", "off"):
            check(
                not any(obs[k] for k in needed[-4:]),
                f"{case}: unexpected prefix counts",
            )
        wait = wait_outcomes(case / "wait.csv", x, obs["save_injected"])
        samples[x] = {k: obs[k] for k in needed}
        samples[x].update(
            {
                f"wait_{key}": wait[key]
                for key in ("start", "ordinary", "save", "squash")
            }
        )
    check(
        len({r["calls"] for r in samples.values()}) == 1,
        f"{name}: number of calls changed",
    )
    # An untouched loan path cannot change the behavior of a hardware-gate ELF.
    if all(
        not r["save_injected"] and not r["wait_start"]
        for x, r in samples.items()
        if x != "sw"
    ):
        ref = samples["off"]
        for x in DELAYS:
            check(
                all(
                    samples[x][k] == ref[k]
                    for k in (
                        "gate_sum_cycles",
                        "gate_to_exit_cycles",
                        "whole_cycles",
                    )
                ),
                f"{name}/{x}: no loan activity but timing changed",
            )
    return samples


def summarize(prefix, rows):
    base = rows["off"]["gate_to_exit_cycles"]
    immediate = rows["0"]["gate_to_exit_cycles"]
    off_window = rows["off"]["gate_sum_cycles"]
    n = rows["off"]["calls"]
    sw = rows["sw"]
    out = []
    for x in POLICIES:
        r = rows[x]
        saved = base - r["gate_to_exit_cycles"]
        win = off_window - r["gate_sum_cycles"]
        out.append(
            dict(
                workload=prefix,
                policy=x,
                **r,
                saved_vs_off=saved,
                saved_vs_off_pct=100 * saved / base,
                saved_vs_immediate=immediate - r["gate_to_exit_cycles"],
                gate_saved_vs_off=win,
                gate_saved_per_call=win / n,
                sw_gate_to_exit_cycles=sw["gate_to_exit_cycles"],
                saved_vs_sw=sw["gate_to_exit_cycles"]
                - r["gate_to_exit_cycles"],
                saved_vs_sw_pct=100
                * (sw["gate_to_exit_cycles"] - r["gate_to_exit_cycles"])
                / sw["gate_to_exit_cycles"],
                gate_cycles_per_call=r["gate_sum_cycles"] / n,
                sw_gate_cycles_per_call=sw["gate_sum_cycles"] / n,
                gate_saved_vs_sw_per_call=(
                    sw["gate_sum_cycles"] - r["gate_sum_cycles"]
                )
                / n,
            )
        )
    return out


def verdict(rows):
    one = {r["policy"]: r for r in rows}
    values = {int(x): one[x]["gate_to_exit_cycles"] for x in DELAYS}
    best = min(values.values())
    return dict(
        best_x=[x for x, v in values.items() if v == best],
        best_gate_to_exit_cycles=best,
        x6_cycles_saved_vs_x0=values[0] - values[6],
        x0_saved_vs_off=one["0"]["saved_vs_off"],
        x6_saved_vs_off=one["6"]["saved_vs_off"],
        best_saved_vs_off=one["off"]["gate_to_exit_cycles"] - best,
        no_activity=all(
            not r["save_injected"] and not r["wait_start"] for r in rows
        ),
        body_borrowed=any(r["body_borrowers"] for r in rows),
    )


def rank(grouped):
    active = {
        name: {
            int(r["policy"]): r["gate_to_exit_cycles"]
            for r in rs
            if r["policy"] in DELAYS
        }
        for name, rs in grouped.items()
        if not verdict(rs)["no_activity"]
    }
    if not active:
        return dict(active=[], pareto=[], minimax_ties=[], max_regret_pct={})
    points = range(9)
    worst = {
        x: max(
            100 * (a[x] - min(a.values())) / min(a.values())
            for a in active.values()
        )
        for x in points
    }
    front = [
        x
        for x in points
        if not any(
            all(a[y] <= a[x] for a in active.values())
            and any(a[y] < a[x] for a in active.values())
            for y in points
        )
    ]
    return dict(
        active=list(active),
        pareto=front,
        minimax_ties=[x for x in front if worst[x] == min(worst.values())],
        max_regret_pct=worst,
    )


def main_sort():
    grouped = {}
    with (ROOT / "delay-sweep.csv").open() as f:
        for row in csv.DictReader(f):
            name = "mainSort/" + row["input"]
            if name not in grouped:
                grouped[name] = []
            grouped[name].append(
                dict(
                    policy=row["policy"],
                    gate_to_exit_cycles=int(row["gate_to_exit_cycles"]),
                    saved_vs_off=int(row["saved_vs_off"]),
                    save_injected=int(row["save_injected"]),
                    wait_start=int(row["wait_started"]),
                    body_borrowers=int(row["retired_body_borrowers"]),
                )
            )
    check(
        len(grouped) == 2 and all(len(v) == 10 for v in grouped.values()),
        "mainSort reference rows",
    )
    return grouped


def plot(groups):
    os.environ.setdefault("MPLCONFIGDIR", str(ROOT / ".matplotlib"))
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import (
        MaxNLocator,
        StrMethodFormatter,
    )

    fig, axes = plt.subplots(
        5, 2, figsize=(11.5, 13.8), constrained_layout=True
    )
    for i, (name, rows) in enumerate(groups.items()):
        for col, (key, title) in enumerate(
            (
                ("saved_vs_off", "Incremental benefit vs. borrowing off"),
                (
                    "saved_vs_sw",
                    "Complete protection benefit vs. software gate",
                ),
            )
        ):
            ax = axes[i, col]
            ys = [r[key] for r in rows if r["policy"] in DELAYS]
            ax.axhline(0, ls="--", lw=1, color="0.4")
            ax.plot(
                range(9),
                ys,
                marker=("o", "s")[col],
                lw=1.7,
                color=("#005e78", "#8c461e")[col],
            )
            ax.scatter(
                [6],
                [ys[6]],
                s=100,
                facecolors="none",
                edgecolors="black",
                linewidths=1.5,
                zorder=3,
            )
            if not any(ys):
                ax.set_ylim(-1, 1)
            ax.set_xticks(range(9))
            ax.yaxis.set_major_locator(MaxNLocator(integer=True, nbins=5))
            ax.yaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
            if i == 0:
                ax.set_title(title, fontsize=12)
            if col == 0:
                ax.set_ylabel(
                    WORKLOADS[name].replace(": ", ":\n") + "\ncycles saved",
                    fontsize=9,
                )
            if i == len(groups) - 1:
                ax.set_xlabel("Wait threshold (CPU cycles)")
            ax.spines[["top", "right"]].set_visible(False)
            ax.grid(axis="y", alpha=0.2)
    fig.suptitle(
        "v5_full: first gate to checked exit\nPositive values are faster. The ring marks x = 6. Each panel uses its own CPU-cycle scale.",
        fontsize=13,
    )
    fig.savefig(ROOT / "sweep.png", dpi=180)
    fig.savefig(ROOT / "sweep.pdf")
    plt.close(fig)


def write_software_baselines(rows):
    # mainSort's software gate ran in the reference batch. Its borrowing scan
    # uses the matching hardware ELF, input and retirement boundaries.
    table = []

    def add(name, policy, calls, sw_call, hw_call, sw_exit, hw_exit):
        table.append(
            dict(
                workload=name,
                policy=policy,
                calls=calls,
                sw_call_cycles_per_call=sw_call,
                hw_call_cycles_per_call=hw_call,
                call_cycles_saved_per_call=sw_call - hw_call,
                sw_gate_to_exit=sw_exit,
                hw_gate_to_exit=hw_exit,
                gate_to_exit_saved=sw_exit - hw_exit,
                gate_to_exit_saved_pct=100 * (sw_exit - hw_exit) / sw_exit,
            )
        )

    for row in rows:
        if row["policy"] != "sw":
            add(
                row["workload"],
                row["policy"],
                row["calls"],
                row["sw_gate_cycles_per_call"],
                row["gate_cycles_per_call"],
                row["sw_gate_to_exit_cycles"],
                row["gate_to_exit_cycles"],
            )
    baseline = (
        Path(os.environ["DASICS_REAL_BATCH"]) / "bzip-main-sort/two-inputs.csv"
    )
    with baseline.open() as f:
        sw_rows = {r["input"]: r for r in csv.DictReader(f)}
    with (ROOT / "delay-sweep.csv").open() as f:
        for r in csv.DictReader(f):
            sw = sw_rows[r["input"]]
            add(
                "mainSort " + r["input"],
                r["policy"],
                1,
                int(sw["gate_cycles_sw"]),
                int(r["gate_cycles"]),
                int(sw["gate_to_guest_exit_cycles_sw"]),
                int(r["gate_to_exit_cycles"]),
            )
    check(len(table) == 70, "Expected 7 workloads and 10 hardware policies")
    write_csv(ROOT / "all-software-baselines.csv", table)


def main():
    groups = {k: summarize(k, measure(k)) for k in WORKLOADS}
    rows = [r for rs in groups.values() for r in rs]
    write_csv(ROOT / "sweep.csv", rows)
    write_csv(
        ROOT / "software-comparison.csv",
        [
            {
                k: r[k]
                for k in (
                    "workload",
                    "policy",
                    "calls",
                    "sw_gate_to_exit_cycles",
                    "gate_to_exit_cycles",
                    "saved_vs_sw",
                    "saved_vs_sw_pct",
                    "sw_gate_cycles_per_call",
                    "gate_cycles_per_call",
                    "gate_saved_vs_sw_per_call",
                    "saved_vs_off",
                )
            }
            for r in rows
        ],
    )
    larger = groups | main_sort()
    report = dict(
        measure="first measured guest call through checked exit; disjoint gate windows also reported separately",
        workload={k: verdict(v) for k, v in larger.items()},
        new_functions=rank(groups),
        with_published_mainSort=rank(larger),
    )
    (ROOT / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    write_csv(
        ROOT / "x0-vs-x6.csv",
        [
            dict(
                input=name,
                **{k: v for k, v in verdict(rs).items() if k != "best_x"},
                best_x=" ".join(map(str, verdict(rs)["best_x"])),
            )
            for name, rs in larger.items()
        ],
    )
    write_csv(
        ROOT / "mixed-ranking.csv",
        [
            dict(
                scope=k,
                x=x,
                eligible="{}".format(" ".join(v["active"])),
                max_relative_loss_pct=v["max_regret_pct"].get(x, ""),
                pareto=x in v["pareto"],
                minimax=x in v["minimax_ties"],
            )
            for k in ("new_functions", "with_published_mainSort")
            for v in (report[k],)
            for x in range(9)
        ],
    )
    write_software_baselines(rows)
    plot(groups)
    print("Validated 55 runs and two archived mainSort input sweeps.")


if __name__ == "__main__":
    main()
