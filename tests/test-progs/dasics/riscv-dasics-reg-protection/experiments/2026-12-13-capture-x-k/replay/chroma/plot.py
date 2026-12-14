# SPDX-License-Identifier: BSD-3-Clause
"""Plot all measured chroma policy cells, relative to hardware without loans."""

import csv
import json
import sys
from pathlib import Path

import matplotlib as mpl

mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties
from matplotlib.ticker import FuncFormatter
from PIL import Image

here = Path(__file__).resolve().parent
source = here / "results/summary.csv"
rows = {r["mode"]: int(r["period"]) for r in csv.DictReader(source.open())}
assert len(rows) == 13 and rows["OFF"] == 19547443
d = {k: rows["OFF"] - v for k, v in rows.items()}
out = here / "results" / sys.argv[1]
out.mkdir()
ink = "#142F44"
muted = "#41596C"
orange = "#A24605"
blue = "#006294"


def font(n, bold=False):
    path = (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-"
        + ("Bold" if bold else "Regular")
        + ".ttc"
    )
    return FontProperties(fname=path, size=n)


with mpl.rc_context(
    {
        "font.family": "DejaVu Sans",
        "pdf.fonttype": 42,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.bottom": False,
        "axes.spines.left": False,
        "axes.unicode_minus": True,
    }
):
    fig, axes = plt.subplots(1, 2, figsize=(11, 6), dpi=168, sharey=True)
    fig.subplots_adjust(
        left=0.10, right=0.981, bottom=0.25, top=0.706, wspace=0.085
    )

    def label(x, y, s, size=10, bold=False, c=ink):
        return fig.text(
            x, y, s, fontproperties=font(size, bold), color=c, va="center"
        )

    label(
        0.047,
        0.923,
        "H.264 色度预测中，等待一拍改变了第三笔借号的收益",
        17,
        True,
    )
    label(
        0.047,
        0.85,
        "相对硬件禁借节省的完整 ROI 周期　·　正值更快　·　v5_full，Foreman，256 次连续调用",
        10.7,
        False,
        muted,
    )
    for x, ax in enumerate(axes):
        ax.set_axisbelow(True)
        ax.set_ylim(-29500, 12250)
        ax.set_xlim(-0.53, 2.53)
        ax.set_yticks([-25000, -20000, -15000, -10000, -5000, 0, 5000, 10000])
        ax.yaxis.set_major_formatter(
            FuncFormatter(lambda n, p: f"{n:,.0f}".replace("-", "−"))
        )
        ax.grid(axis="y", color="#DCE4E9", lw=0.75)
        ax.axhline(0, color="#546F82", lw=1.1)
        ax.tick_params(
            axis="both", length=0, labelsize=9.4, colors=muted, pad=5
        )
        ax.set_xticks(
            range(3),
            ["K = 2", "K = 3", "K 不限"],
            fontproperties=font(10.5, True),
        )
        ax.set_title(
            ["A    立即借号  (x = 0)", "B    等待一拍  (x = 1)"][x],
            loc="left",
            fontproperties=font(12, True),
            color=ink,
            pad=11,
        )
        for j, (code, color, title) in enumerate(
            [("R", orange, "等待 SAVE 退休"), ("C", blue, "锁存后放行")]
        ):
            y = [d[f"{code}{x}{k}"] for k in "23U"]
            positions = [i + (j - 0.5) * 0.414 for i in range(3)]
            ax.bar(
                positions,
                y,
                width=0.337,
                facecolor=("#FCEAD9" if j == 0 else color),
                edgecolor=color,
                hatch="///" if j == 0 else None,
                lw=1.1,
                label=title,
            )
            for pos, value in zip(positions, y):
                ax.annotate(
                    f"{value:+,}".replace("-", "−"),
                    (pos, value),
                    textcoords="offset points",
                    xytext=(0, 4 if value >= 0 else -4),
                    va="bottom" if value >= 0 else "top",
                    ha="center",
                    fontsize=8.9,
                    fontweight="bold",
                    color=color,
                )
    fig.legend(
        *axes[0].get_legend_handles_labels(),
        bbox_to_anchor=(0.982, 0.806),
        ncol=2,
        loc="upper right",
        frameon=False,
        prop=font(10),
        columnspacing=1.2,
        borderpad=0.15,
    )
    label(
        0.048,
        0.135,
        "锁存后放行时，K 从 2 增至 3，立即借号节省 2,186 拍，等待一拍则多用 15,164 拍。",
        11,
        True,
    )
    label(
        0.048,
        0.068,
        "同一模拟器与客体，每档一次确定性运行。基线 19,547,443 拍，从首次进门到客体退出。",
        9.5,
        False,
        muted,
    )
    for fmt in ("png", "pdf"):
        fig.savefig(out / ("chroma-xk." + fmt), dpi=168, facecolor="white")
    plt.close(fig)
with Image.open(out / "chroma-xk.png") as img:
    assert img.size == (1848, 1008)
    img.verify()
(out / "provenance.json").write_text(
    json.dumps(
        dict(
            input="../summary.csv",
            field="period",
            delta="OFF minus selected mode",
            cycles_saved=d,
            font="Noto Sans CJK",
            matplotlib=mpl.__version__,
            dpi=168,
            missing=0,
            aggregation="One deterministic run per cell, no fitted lines or confidence intervals.",
            alt="With capture-time issue, a third loan improves ROI by 2186 cycles for x=0 but costs 15164 cycles for x=1.",
        ),
        indent=2,
    )
    + "\n"
)
