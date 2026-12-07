# SPDX-License-Identifier: BSD-3-Clause
"""Compare the first complete mainSort call through caller verification."""

import argparse
import csv
import json
import os
from pathlib import Path

from wait_counts import wait_outcomes

LABELS = {"program": "input.program 5", "dryer": "dryer.jpg 2"}
DELAYS = range(9)
POLICIES = ("off", *map(str, DELAYS))


def write_csv(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def measurements(batch, baseline):
    with (baseline / "bzip-main-sort/two-inputs.csv").open() as stream:
        references = {row["input"]: row for row in csv.DictReader(stream)}
    rows, latencies = [], []
    costs = {}
    for dataset, label in LABELS.items():
        reference = references[label]
        inputs = {}
        for policy in POLICIES:
            case = batch / dataset / policy
            result = json.loads((case / "result.json").read_text())
            if (result["dataset"], result["policy"], result["status"]) != (
                dataset,
                policy,
                "PASS",
            ):
                raise ValueError(f"{case}: unexpected result identity")
            end = result["gate_to_exit_cycles"]
            gate = result["gate_cycles"]
            tail = result["post_return_cycles"]
            if gate <= 0 or tail < 0 or end != gate + tail:
                raise ValueError(f"{case}: invalid timing interval")
            if result["qemu_bytes"] != int(reference["correct_output_bytes"]):
                raise ValueError(f"{case}: unverified output")
            if policy in ("off", "0"):
                mode = "off" if policy == "off" else "on"
                counts = {
                    "gate_to_guest_exit_cycles": end,
                    "gate_cycles": gate,
                    "whole_program_cycles": result["whole_program_cycles"],
                }
                if any(
                    v != int(reference[f"{k}_{mode}"])
                    for k, v in counts.items()
                ):
                    raise ValueError(f"{case}: reference timing differs")
            inputs[policy] = result
        off, immediate = inputs["off"], inputs["0"]
        costs[dataset] = {
            x: inputs[str(x)]["gate_to_exit_cycles"] for x in DELAYS
        }
        for policy, result in inputs.items():
            end = result["gate_to_exit_cycles"]
            saved = off["gate_to_exit_cycles"] - end
            durations = {}
            counts = wait_outcomes(
                batch / dataset / policy / "wait.csv",
                policy,
                result["save_injected"],
                durations,
            )
            rows.append(
                dict(
                    input=label,
                    policy=policy,
                    gate_to_exit_cycles=end,
                    saved_vs_off=saved,
                    saved_vs_off_pct=100 * saved / off["gate_to_exit_cycles"],
                    saved_vs_immediate=immediate["gate_to_exit_cycles"] - end,
                    gate_cycles=result["gate_cycles"],
                    gate_saved_vs_off=off["gate_cycles"]
                    - result["gate_cycles"],
                    post_return_cycles=result["post_return_cycles"],
                    whole_program_cycles=result["whole_program_cycles"],
                    save_injected=result["save_injected"],
                    save_retired=result["save_retired"],
                    load_injected=result["load_injected"],
                    load_retired=result["load_retired"],
                    retired_body_borrowers=result["body_borrowers"],
                    wait_started=counts["start"],
                    wait_normal=counts["ordinary"],
                    wait_borrow=counts["save"],
                    wait_squashed=counts["squash"],
                    normal_before_deadline=counts["ordinary_before_deadline"],
                    normal_at_or_after_deadline=counts[
                        "ordinary_at_or_after_deadline"
                    ],
                )
            )
            if policy not in ("off", "0"):
                latencies.append(
                    dict(
                        input=dataset,
                        x=int(policy),
                        opportunities=counts["start"],
                        used_normal=counts["ordinary"],
                        squashed=counts["squash"],
                        injected=counts["save"],
                        **{
                            event
                            + "_latency_hist": json.dumps(
                                dict(sorted(durations.get(event, {}).items()))
                            )
                            for event in ("save", "ordinary", "squash")
                        },
                    )
                )
    return rows, latencies, costs


def select(costs, program_off):
    program, dryer = costs["program"], costs["dryer"]
    preserved = [x for x in DELAYS if dryer[x] <= dryer[0]]
    selected = min(preserved, key=lambda x: (program[x], x))
    minima = {n: min(v.values()) for n, v in costs.items()}
    pareto = [
        x
        for x in DELAYS
        if not any(
            program[y] <= program[x]
            and dryer[y] <= dryer[x]
            and (program[y] < program[x] or dryer[y] < dryer[x])
            for y in DELAYS
        )
    ]
    regret = {
        x: max((v[x] - minima[n]) / minima[n] for n, v in costs.items())
        for x in DELAYS
    }
    ties = [x for x in DELAYS if regret[x] == min(regret.values())]
    return dict(
        comparison="one first complete mainSort per official input; gate entry through caller verification and exit",
        tested_delays=list(DELAYS),
        minimum_cycles_points={
            n: [x for x in DELAYS if v[x] == minima[n]]
            for n, v in costs.items()
        },
        preserves_dryer_immediate_savings=preserved,
        selected=selected,
        program_improves_over_immediate=program[selected] < program[0],
        program_breaks_even_vs_off=program[selected] <= program_off,
        preserves_dryer_and_eliminates_program_loss=[
            x for x in preserved if program[x] <= program_off
        ],
        pareto=pareto,
        minimax_relative_regret_point=min(ties),
        minimax_ties=ties,
        minimax_nondominated=[x for x in pareto if x in ties],
        max_relative_regret_pct={
            x: 100 * value for x, value in regret.items()
        },
        selection_rule="Among points matching or beating dryer.jpg x=0, minimize input.program cycles; prefer smaller x for equal input.program cycles.",
    )


def plot(outdir, rows, selected):
    os.environ.setdefault("MPLCONFIGDIR", str(outdir / ".matplotlib"))
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import (
        MaxNLocator,
        StrMethodFormatter,
    )

    fig, axes = plt.subplots(2, 2, figsize=(10.4, 6.4), layout="constrained")
    for row, label in enumerate(LABELS.values()):
        values = [
            r for r in rows if r["input"] == label and r["policy"] != "off"
        ]
        for col, metric in enumerate(("saved_vs_off", "saved_vs_immediate")):
            ax = axes[row, col]
            ys = [r[metric] for r in values]
            ax.axhline(0, color="#50585e", lw=0.85, ls="--", zorder=0)
            ax.plot(
                DELAYS,
                ys,
                marker=("o", "s")[row],
                color=("#176e80", "#a14918")[row],
            )
            ax.scatter(
                [selected],
                [ys[selected]],
                s=105,
                facecolors="none",
                edgecolors="#111",
                zorder=3,
            )
            ax.set_xticks(DELAYS)
            ax.yaxis.set_major_locator(MaxNLocator(nbins=5, integer=True))
            ax.yaxis.set_major_formatter(StrMethodFormatter("{x:,.0f}"))
            ax.grid(axis="y", alpha=0.22)
            ax.spines[["top", "right"]].set_visible(False)
            if row == 0:
                ax.set_title(
                    (
                        "Cycles saved vs. borrowing off",
                        "Cycles saved vs. immediate borrowing",
                    )[col]
                )
            if col == 0:
                ax.set_ylabel(f"{label}\nCPU cycles")
            if row == 1:
                ax.set_xlabel("Delay before borrowing (CPU cycles)")
    fig.suptitle(
        "mainSort on v5_full · gate entry through checked exit\n"
        "Positive values are faster. Ring marks the selected delay."
    )
    fig.savefig(outdir / "delay-sweep.png", dpi=175)
    fig.savefig(outdir / "delay-sweep.pdf")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", type=Path, default=Path.cwd())
    parser.add_argument("--outdir", type=Path)
    parser.add_argument(
        "--baseline",
        type=Path,
        default=os.environ.get("DASICS_REAL_BATCH"),
        help="reference run produced by real_spec_borrowing/run.sh",
    )
    args = parser.parse_args()
    if args.baseline is None:
        parser.error("supply --baseline or DASICS_REAL_BATCH")
    out = (args.outdir or args.batch).resolve()
    rows, latencies, costs = measurements(args.batch, args.baseline)
    program_off = next(
        r["gate_to_exit_cycles"]
        for r in rows
        if r["input"] == LABELS["program"] and r["policy"] == "off"
    )
    choice = select(costs, program_off)
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "delay-sweep.csv", rows)
    write_csv(out / "wait-outcomes.csv", latencies)
    (out / "selection.json").write_text(json.dumps(choice, indent=2) + "\n")
    plot(out, rows, choice["selected"])
    print(f"PASS {len(rows)} mainSort cases; selected x={choice['selected']}")


if __name__ == "__main__":
    main()
