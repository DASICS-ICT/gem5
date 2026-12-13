# SPDX-License-Identifier: BSD-3-Clause
"""Plot the fixed chroma cohort using unbinned, paired observations."""

import csv
import json
import statistics
from pathlib import Path

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties
from PIL import Image

HERE = Path(__file__).resolve().parent
root = HERE / "chroma-results"
file = root / "paired228.csv"
with file.open() as fp:
    rows = list(csv.DictReader(fp))
assert len(rows) == 228
x = [int(i["call"]) for i in rows]
assert len(set(x)) == len(x)
issue = [int(i["issue_saved_vs_s0"]) for i in rows]
retire = [int(i["retire_saved_vs_s0"]) for i in rows]
gate = [int(i["gate_saved_vs_s0"]) for i in rows]
assert min(issue + retire + gate) > 0
# The labels and axis limits describe this specific paired measurement.
assert [statistics.median(v) for v in (issue, retire, gate)] == [67, 26, 164]
assert sum(gate) == 36866 and max(gate) == gate[x.index(205)] == 767
blue = "#005C94"
orange = "#A74118"
teal = "#007064"
ink = "#162D40"
sub = "#385164"
grid = "#DBE4E9"
ft = "/usr/share/fonts/opentype/noto/NotoSansCJK-"


def style(size, bold=False):
    return FontProperties(
        fname=ft + ("Bold" if bold else "Regular") + ".ttc", size=size
    )


def label(x, y, txt, size=11, bold=False, color=ink, align="left"):
    fig.text(
        x,
        y,
        txt,
        fontproperties=style(size, bold),
        color=color,
        ha=align,
        va="center",
    )


def note(ax, y, i, xn, yn, col):
    ax.annotate(
        f"#{x[i]}   +{y[i]}",
        (x[i], y[i]),
        (xn, yn),
        color=col,
        va="center",
        fontsize=9.8,
        fontweight="bold",
        arrowprops=dict(arrowstyle="-", color=col, lw=0.9),
    )


with mpl.rc_context(
    {
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.left": False,
        "axes.spines.bottom": False,
        "font.family": "DejaVu Sans",
        "axes.unicode_minus": False,
    }
):
    fig = plt.figure(figsize=(11.2, 6.9), dpi=175, facecolor="white")
    label(
        0.075,
        0.942,
        "色度预测中，228 条目标加法都提前发射，所在调用也都缩短",
        18,
        True,
    )
    label(
        0.075,
        0.884,
        "完整 v5_full  ·  H.264 Foreman  ·  每个点表示一个原始样本，正值表示全放行相对仅 s0 提前放行节省的周期数",
        11,
        False,
        sub,
    )
    label(0.075, 0.8, "A   指令相对门入口提前的周期数", 12, True)
    label(0.793, 0.8, "●   发射中位数 67 拍", 11, True, blue, "right")
    label(0.954, 0.8, "◆   退休中位数 26 拍", 11, True, orange, "right")
    label(0.075, 0.465, "B   从进门到返回节省的周期数", 12, True)
    label(
        0.954,
        0.465,
        "中位数 164 拍     合计 36,866 拍",
        11,
        True,
        teal,
        "right",
    )
    a = fig.add_axes([0.085, 0.552, 0.87, 0.206])
    b = fig.add_axes([0.085, 0.176, 0.87, 0.237])
    for ax, m, ticks in [
        (a, 250, [0, 50, 100, 150, 200, 250]),
        (b, 825, [0, 200, 400, 600, 800]),
    ]:
        ax.set_ylim(-8, m)
        ax.set_xlim(0, 257)
        ax.set_xticks([1, 32, 64, 96, 128, 160, 192, 224, 256])
        ax.set_yticks(ticks)
        ax.tick_params(colors=sub, labelsize=10, length=0, pad=7)
        ax.grid(axis="y", color=grid, lw=0.8)
        ax.axhline(0, color="#8295A2", lw=0.9)
        ax.set_axisbelow(True)
    a.tick_params(labelbottom=False)
    a.scatter(x, issue, color=blue, marker="o", s=6, zorder=3)
    a.scatter(x, retire, color=orange, marker="D", s=5, zorder=3)
    b.scatter(x, gate, color=teal, s=8, zorder=3)
    note(a, issue, issue.index(max(issue)), 18, 211, blue)
    note(b, gate, gate.index(max(gate)), 215, 736, teal)
    label(0.516, 0.093, "色度预测的原始调用序号", 11, False, sub, "center")
    label(
        0.075,
        0.038,
        "0xb754e 处的 c.add，按函数体内第 194 条客体指令配对。上下图纵轴刻度不同。未纳入原样本的 28 次调用留空。",
        9.5,
        False,
        sub,
    )
    stem = root / "chroma_228"
    fig.savefig(stem.with_suffix(".png"), dpi=175, facecolor="white")
    plt.close(fig)
with Image.open(stem.with_suffix(".png")) as im:
    manifest = {
        "source": file.name,
        "n": len(x),
        "dpi": im.info["dpi"],
        "size": im.size,
        "mode": im.mode,
        "font": ft + "{Regular,Bold}.ttc",
        "matplotlib": mpl.__version__,
        "selection": "Historical 228 calls, matched by retired guest order within body. No missing values, smoothing or binning.",
        "metric": "Paired difference, s0 minus all, in CPU cycles. Issue and retirement are relative to each gate entry. The gate duration excludes time after the return marker.",
        "alt": "All 228 instructions issued and retired earlier. Median issue lead 67 cycles, median retirement lead 26 cycles, median gate reduction 164 cycles. Call 205 saved 767 gate cycles.",
    }
    print(manifest)
    assert tuple(round(z) for z in im.info["dpi"]) == (175, 175)
    stem.with_suffix(".json").write_text(json.dumps(manifest, indent=2) + "\n")
