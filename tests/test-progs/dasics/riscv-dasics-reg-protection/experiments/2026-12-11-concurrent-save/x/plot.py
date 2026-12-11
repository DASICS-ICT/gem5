# SPDX-License-Identifier: BSD-3-Clause
"""Plot the seven fixed-delay measurements relative to their own software gates."""

import csv
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator

root = Path(__file__).resolve().parent
with (root / "x-sweep.csv").open() as table:
    rows = {(r["workload"], r["policy"]): r for r in csv.DictReader(table)}
names = {
    "program": "bzip2  mainSort / input.program",
    "dryer": "bzip2  mainSort / dryer.jpg",
    "dct": "H.264  dct_luma_16x16",
    "dist": "H.264  find_distortion",
    "huff-program": "bzip2  Huffman replay / input.program",
    "huff-dryer": "bzip2  Huffman replay / dryer.jpg",
    "strtok": "SoPlex  strtok",
}
styles = {
    "old": dict(
        color="#0072B2",
        linestyle="--",
        marker="o",
        markerfacecolor="none",
        markersize=5.8,
    ),
    "new": dict(color="#B44C00", linestyle="-", marker="x", markersize=6),
}
fig, axes = plt.subplots(4, 2, figsize=(10.0, 10.1))
for ax, (case, title) in zip(axes.flat, names.items()):
    for side, sty in styles.items():
        base = int(rows[case, "sw"][side + "_roi"])

        def gain(key):
            return 100 * (base - int(rows[case, key][side + "_roi"])) / base

        ax.plot(range(9), [gain(str(i)) for i in range(9)], lw=1.5, **sty)
        ax.plot(
            [10],
            [gain("off")],
            linestyle="none",
            **{key: value for key, value in sty.items() if key != "linestyle"},
        )
    ax.axhline(0, color="#888888", linewidth=0.7, zorder=0)
    ax.set_xlim(-0.4, 10.45)
    ax.set_xticks([*range(9), 10], [*map(str, range(9)), "off"])
    ax.yaxis.set_major_locator(MaxNLocator(5))
    ax.ticklabel_format(useOffset=False, style="plain", axis="y")
    ax.tick_params(labelsize=9)
    ax.spines[["top", "right"]].set_visible(False)
    ax.set_title(title, loc="left", fontsize=11, fontweight="bold")
    ax.grid(axis="y", alpha=0.18)
last = axes.flat[-1]
last.axis("off")
last.legend(
    handles=[
        Line2D([0], [0], label=title, **styles[side])
        for side, title in [
            ("old", "Single outstanding loan"),
            ("new", "Concurrent loans"),
        ]
    ],
    loc="upper left",
    frameon=False,
    fontsize=11,
)
last.text(
    0.03,
    0.45,
    "Positive = fewer cycles than software.\n"
    "Off = borrowing disabled.\nY-axis scales vary by workload.",
    fontsize=10,
    linespacing=1.55,
    transform=last.transAxes,
    va="top",
)
fig.suptitle(
    "Waiting for a free physical register",
    fontsize=17,
    fontweight="bold",
    x=0.1,
    ha="left",
)
fig.text(
    0.1,
    0.945,
    "Full v5_full  |  First gate entry through checked guest exit",
    fontsize=11,
)
fig.supylabel(
    "Cycles saved relative to the software gate (%)", x=0.015, fontsize=12
)
fig.supxlabel(
    "Wait after first shortage, x (CPU cycles)", y=0.018, fontsize=12
)
fig.subplots_adjust(
    left=0.115, right=0.975, top=0.90, bottom=0.07, hspace=0.75, wspace=0.26
)
fig.savefig(root / "x-sweep.png", dpi=180, facecolor="white")
