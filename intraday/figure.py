"""Optional exhibit. Needs Matplotlib and Noto Sans CJK (or pass CJK_FONT path)."""
from pathlib import Path
import os
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.font_manager import FontProperties

base = Path(__file__).resolve().parent / "results"
df = pd.read_csv(base / "holdout.csv")
font = FontProperties(fname=os.environ.get(
    "CJK_FONT", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"))
names = dict(M="尾盘动量", B="区间突破", R="早盘反转", V="放量突破", N="超常涨幅",
             D="下跌次日", F="月初首日")
ink, grey, teal, orange = "#122b3b", "#506778", "#087d77", "#b44126"
fig, ax = plt.subplots(figsize=(11, 10.8), dpi=150, facecolor="white")
fig.subplots_adjust(left=.31, right=.78, bottom=.105, top=.845)
ax.spines[:].set_visible(False)
ax.set_yticks([])
ax.tick_params(axis="x", colors=grey, length=0, pad=9)
ax.xaxis.grid(True, color="#e3eaf0", linewidth=.7)
ax.set_axisbelow(True)
ax.axvline(0, color=grey, lw=1.1)
ax.set_ylim(-.9, len(df)+.35)
bound = np.ceil(max(-df.ci_low_day_bp.min(), df.ci_high_day_bp.max()))
ax.set_xlim(-bound, bound)
ax.set_xticks(np.arange(-bound, bound+1, 2 if bound > 4 else 1))
ax.tick_params(labelsize=10)

def title(x, y, txt, size, color=ink, align="left"):
    fig.text(x, y, txt, fontsize=size, color=color, fontproperties=font, ha=align, va="center")


def label(x, y, txt, size=10, color=ink, align="left"):
    ax.text(x, y, txt, transform=ax.get_yaxis_transform(), color=color,
            fontproperties=font, fontsize=size, va="center", ha=align, clip_on=False)

title(.052, .948, "日内信号扣费后，每个交易日能赚多少？", 21)
title(.053, .905, "历史留出期  2022–2025    /    QQQ 分钟数据仅至 2023 年底    /    空仓日计入均值", 11, grey)
for x, txt, align in [(.053,"标的","left"),(.163,"信号","left"),(.545,"日均净收益及 95% 区间（bp）","center"),
                      (.85,"笔数","right"),(.953,"净年化","right")]:
    title(x,.861,txt,10,grey,align)
for i, row in df.iterrows():
    y = len(df)-1-i + (.65 if i < 10 else 0)
    if i == 10:
        ax.axhline(y+1, xmin=0, xmax=1, lw=1.2, color="#a6b8bf")
    color = teal if row.day_bp > 0 else orange
    ax.plot([row.ci_low_day_bp, row.ci_high_day_bp], [y, y], color=color, lw=1.7)
    ax.scatter(row.day_bp, y, color=color, s=39, zorder=3, edgecolor="white", linewidth=.75)
    label(-.546, y, row.ticker)
    label(-.313, y, row.rule+"   "+names[row.rule])
    label(1.148, y, str(row.trades), color=grey, align="right")
    label(1.366, y, f"{row.cagr_pct:+.2f}%", color=color, align="right")
title(.052, .049, "横线为单项 20 日区块重采样区间，未作多重校正。零线左侧为负。下方 D、F 使用开收盘代理。", 10, grey)
title(.052, .023, "来源  intraday/results/holdout.csv    ·    1 bp = 0.01%    ·    各市场以本币独立核算", 9, grey)
fig.savefig(base / "holdout.png", dpi=150)
