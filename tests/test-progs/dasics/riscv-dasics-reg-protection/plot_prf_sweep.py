# SPDX-License-Identifier: BSD-3-Clause
"""Plot the measured call-cycle gains from the complete integer PRF sweep."""

import argparse
import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

COLORS = ("#245875", "#A84720")


def read_curve(path):
    with path.open(newline="") as source:
        rows = list(csv.DictReader(source))
    rows.sort(key=lambda r: int(r["integer_physical_registers"]), reverse=True)
    capacities = [int(r["integer_physical_registers"]) for r in rows]
    if capacities != list(range(128, 47, -1)) or any(
        row["status"] != "PASS" for row in rows
    ):
        raise ValueError(
            "The threshold figure requires every capacity from 128 to 48 to pass"
        )
    return (
        capacities,
        [int(r["g0_cycles"]) for r in rows],
        [int(r["g12_cycles"]) for r in rows],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    x, g0, g12 = read_curve(args.csv_path)
    first = next((i for i, value in enumerate(g12) if value <= 0), None)
    if first is None or first == 0:
        raise ValueError(
            "Expected an observed crossing from positive to nonpositive gain"
        )
    left, right = max(0, first - 4), min(len(x), first + 4)
    fig, axes = plt.subplots(1, 2, figsize=(10.8, 4.5), width_ratios=(1.6, 1))
    fig.subplots_adjust(
        left=0.082, right=0.985, bottom=0.16, top=0.76, wspace=0.26
    )
    fig.suptitle(
        "Hardware gate savings as the integer register file shrinks",
        fontsize=15,
        x=0.082,
        y=0.965,
        ha="left",
        fontweight="semibold",
    )
    fig.text(
        0.082,
        0.858,
        "ROB = 128  ·  One measured cold call per condition",
        fontsize=10,
        color="#414B55",
    )
    for ax, indexes, title in (
        (axes[0], slice(None), "Full sweep"),
        (axes[1], slice(left, right), "First nonpositive 12-register gain"),
    ):
        domain = x[indexes]
        ax.plot(
            domain,
            g0[indexes],
            color=COLORS[0],
            ls="--",
            marker="s",
            ms=3,
            lw=1.3,
            label="0 s registers overwritten (G₀)",
        )
        ax.plot(
            domain,
            g12[indexes],
            color=COLORS[1],
            marker="o",
            ms=3.6,
            lw=1.55,
            label="12 s registers overwritten (G₁₂)",
        )
        ax.axhline(0, color="#343A40", lw=1, zorder=0)
        ax.set_xlim(domain[0] + 0.4, domain[-1] - 0.4)
        ax.set_title(title, loc="left", fontsize=11)
        ax.set_xlabel("Integer physical registers (descending)", fontsize=10)
        ax.yaxis.set_major_locator(MaxNLocator(6, integer=True))
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#D7DCE0", lw=0.65)
        ax.spines[["top", "right"]].set_visible(False)
        ax.tick_params(labelsize=9)
    axes[0].set_ylabel("Software − hardware (cycles per call)")
    axes[0].set_xticks([128, 112, 96, 80, 64, 48])
    axes[0].axvspan(
        x[right - 1], x[left], color="#404954", alpha=0.08, zorder=-1
    )
    axes[1].set_xticks(x[left:right])
    for i, xytext in ((first - 1, (-35, 19)), (first, (34, -21))):
        axes[1].annotate(
            f"{x[i]}: {g12[i]:+d}",
            xy=(x[i], g12[i]),
            xytext=xytext,
            textcoords="offset points",
            ha="center",
            fontsize=9,
            color="#552510",
            fontweight="semibold",
            arrowprops=dict(arrowstyle="-", color="#71574A", lw=0.8),
            bbox=dict(facecolor="white", edgecolor="none", pad=1.5),
        )
    fig.legend(
        *axes[0].get_legend_handles_labels(),
        loc="upper right",
        bbox_to_anchor=(0.993, 0.913),
        frameon=False,
        ncol=2,
        fontsize=9,
    )
    fig.savefig(
        args.output,
        dpi=180,
        facecolor="white",
        metadata={
            "Title": "DASICS integer PRF downsweep",
            "Description": f"Source: {args.csv_path.name}. Gain is software-gate cycles minus hardware-gate cycles.",
        },
    )
    plt.close(fig)


if __name__ == "__main__":
    main()
