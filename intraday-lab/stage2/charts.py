"""Static scientific figures from the public ledgers only.

Run python charts.py after verification. Noto Sans CJK fonts or the two
CJK_FONT environment variables described in the README are required.
No market data, credentials, or network access are used.
"""
import argparse
from pathlib import Path
import sys

import numpy as np
import pandas as pd

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME.parent))
from figures import (GRID, INK, MINUS, MUTED, OBS, SECOND, label, letter, new, plt)  # noqa: E402
from matplotlib.ticker import FuncFormatter, MaxNLocator  # noqa: E402

ROOT = HOME/"results"
TEST = ROOT/"test"
OUT = HOME/"figures"
NAVY = "#183A54"
MID = "#849CA8"
RULE_NAMES = {
    "B.3": "原有 3 只指数基金", "B.12": "扩至 12 只 · 加入行业",
    "B.30": "扩至 30 只 · 风格和产业", "B.39": "扩至 39 只 · 加入海外",
    "X.65": "原有 65 股", "X.sp": "当天标普 500", "X.100": "标普内高流动性 100 股",
    "X.sec": "按历史申报建池", "X.ex": "申报池剔除同期标普",
    "X.midas": "历史普通股名单", "X.midas_ex": "普通股名单剔除标普",
    "P.add": "调入标普前的尾盘", "P.drop": "转入中小盘的调出股",
    "P.end": "月末股债再平衡", "H.bls": "CPI 或非农公布后", "H.fed": "议息后指数共振",
    "H.panic": "大跌次日反弹", "N.eps": "正式季报同比改善", "N.buy": "内部人直接买入",
    "N.up": "业绩披露后高开", "N.down": "业绩披露后低开修复", "N.break": "业绩披露后放量突破"}
OVERVIEW = ["B.3", "B.12", "B.30", "B.39", "X.65", "X.sp", "X.100", "X.sec", "X.ex"]
EVENTS = ["N.up", "N.down", "N.break", "N.eps", "N.buy", "P.add", "P.drop", "P.end", "H.bls", "H.fed", "H.panic"]
GROUPS = [("B", "首小时同涨"), ("M", "换月"), ("V", "波动带"), ("F", "议息前")]


def save(fig, out, file):
    out.mkdir(exist_ok=True, parents=True)
    fig.savefig(out/file, dpi=175, metadata={"Software": "Intraday Lab, stage two"})
    plt.close(fig)


def signed(v, precision=1):
    if not np.isfinite(v):
        return "—"
    if abs(v) < .5*10**(-precision):
        return f"{0.:.{precision}f}"
    return f"{v:+.{precision}f}".replace("-", "−")


def text(a, x, y, s, size=11, color=INK, bold=False, align="left"):
    a.text(x, y, s, fontsize=size, color=color, va="center", ha=align, clip_on=False,
           fontproperties=letter(bold), transform=a.get_yaxis_transform())


def frame(title, subtitle, blocks, columns, axis, xlabel, height=7.2):
    fig = new((12.6, height))
    label(fig, .035, .949, title, size=19, bold=True)
    label(fig, .035, .889, subtitle, size=11, color=MUTED)
    floor, top = .153, .788
    locations = []
    headers = []
    for group, items in blocks:
        headers.append((group, len(locations)))
        locations.extend(items)
    max_rows = len(locations)+.96*len(blocks)
    left, right = axis
    ax = fig.add_axes((left, floor, right-left, top-floor))
    ax.set_ylim(max_rows-.5, -.5)
    ax.set_yticks([])
    ax.set_xlim(0, 1)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=5, steps=[1, 2, 2.5, 5, 10]))
    ax.tick_params(pad=6, labelsize=10)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, pos: f"{x:g}".replace("-", "−")))
    ax.set_axisbelow(True)
    ax.grid(axis="x", lw=.65, color=GRID)
    ax.axvline(0, color=MID, lw=1.15, zorder=1)
    def coord(x):
        return (x-left)/(right-left)
    label(fig, .035, .811, "账户与筛选范围", 10, MUTED, True)
    label(fig, .5*(left+right), .811, xlabel, 10, MUTED, True, "center")
    for x, name in columns:
        label(fig, x, .811, name, 10, MUTED, True, "right")
    for j, (name, i) in enumerate(headers):
        y = i+.96*j
        ax.axhspan(y-.46, y+.42, xmin=coord(.032), xmax=coord(.968), color="#EAF2F3",
                   linewidth=0, clip_on=False, zorder=2)
        text(ax, coord(.04), y, name, size=10.4, bold=True, color=NAVY)
    marks = []
    for i, key in enumerate(locations):
        y = float(i)+.96*sum(start <= i for _, start in headers)
        text(ax, coord(.04), y, key, size=10, color=NAVY, bold=True)
        text(ax, coord(.131), y, RULE_NAMES[key], size=10.7)
        marks.append((key, y))
    return fig, ax, coord, marks


def bounds(ax, array, gap=.1):
    lo = min(0., np.nanmin(array))
    hi = max(0., np.nanmax(array))
    padding = (hi-lo)*gap if hi > lo else 1.
    ax.set_xlim(lo-padding, hi+padding)


def paths(out):
    """Compare actual held-out month ends with the frozen prior-rate reference."""
    data = pd.read_csv(TEST/"test/daily.csv.gz", index_col="date", float_precision="round_trip")
    factors = pd.read_csv(TEST/"cash_months.csv", float_precision="round_trip")
    factors = factors.loc[factors.window.eq("test")].set_index("month")
    cash = 100*((factors.first_100*factors.rest_100).cumprod()-1)
    stats = pd.read_csv(TEST/"summary.csv").set_index(["rule", "scenario"])
    checks = pd.read_csv(TEST/"opportunity.csv").set_index("benchmark")
    assert len(data) == 813 and len(cash) == 39
    assert abs(cash.iloc[-1]-checks.at["prior_DGS3MO", "total_pct"]) < 1e-6
    panels = [
        ("三只同涨后择强", "B.3/base", "B.39/base", "核心三只", "固定 39 只",
         (-15, 31), [-10, 0, 10, 20, 30]),
        ("披露后高开", "N.up/base", "N.up/stress_late", "基准", "加压并延迟",
         (-10, 96), [0, 30, 60, 90]),
        ("换月与披露后突破", "M.QQQ/base", "N.break/base", "换月买 QQQ", "披露后突破",
         (-27, 21), [-20, -10, 0, 10, 20]),
        ("开盘放量突破", "X.65/base", "X.sec/base", "原 65 股", "历史申报股池",
         (-62, 22), [-60, -40, -20, 0, 20]),
    ]
    fig = new((12.6, 8.7))
    label(fig, .035, .951, "留出期的 39 个月末，哪些账户跑赢了现金？", 18.5, INK, True)
    label(fig, .035, .897, "2023 年 1 月至 2026 年 3 月。线条表示自期初以来的累计净收益，图例列期末值。纵轴刻度不同。", 11.3, MUTED)
    for i, (title, first, second, name, alt, ylim, ticks) in enumerate(panels):
        x, y = .074+.491*(i % 2), .554-.393*(i//2)
        a = fig.add_axes([x, y, .391, .213])
        a.set_xlim(0, 39)
        a.set_ylim(*ylim)
        a.set_yticks(ticks)
        a.yaxis.set_major_formatter(FuncFormatter(lambda v, p: f"{v:g}%".replace("-", "−")))
        a.set_xticks([0, 12, 24, 36], ["起点", "2023 年末", "2024 年末", "2025 年末"],
                     fontproperties=letter())
        a.tick_params(labelsize=9.6, pad=5)
        a.set_axisbelow(True)
        a.grid(color=GRID, lw=.58)
        a.axhline(0, color=MID, lw=.9)
        a.plot(range(40), np.r_[0., cash], color=MUTED, lw=1.35, ls=(0, (3, 2)))
        label(fig, x-.029, y+.298, title, 13.2, INK, True)
        for j, (column, short, tone) in enumerate(((first, name, OBS), (second, alt, SECOND))):
            curve = 100*((1+data[column]).cumprod().groupby(data.index.str[:7]).last()-1)
            assert curve.index.equals(cash.index) and curve.min() > ylim[0] and curve.max() < ylim[1]
            assert abs(curve.iloc[-1]-stats.at[tuple(column.split("/")), "total_pct"]) < 1e-6
            a.plot(range(40), np.r_[0., curve], lw=1.8, color=tone,
                   ls="-" if not j else (0, (6, 1.8)))
            label(fig, x-.029+j*.22, y+.254, short+"   "+signed(curve.iloc[-1], 2)+"%", 10.9, tone, True)
    label(fig, .035, .068, "灰色短虚线   三个月期美债利率参照   "+signed(cash.iloc[-1], 2)+"%", 10.6, MUTED, True)
    label(fig, .41, .068, "交易账户不计闲钱利息。利率参照按此前可见利率计息，不是券商承诺收益。", 10.1, MUTED)
    label(fig, .035, .028, "除标明加压并延迟外，均为基准费用。月末曲线不显示月内回撤。每条曲线独立起算，不可相加。", 10.1, MUTED)
    save(fig, out, "paths.png")


def pools(out):
    blocks = [("首小时同涨后择强  /  每个信号日只买一只", OVERVIEW[:4]),
              ("开盘放量突破  /  每天最多买三只", OVERVIEW[4:]),
              ("同一突破规则  /  追加的证券身份对照，不参与晋级", ["X.midas", "X.midas_ex"])]
    p = pd.concat([pd.read_csv(x) for x in [ROOT/"validate/summary.csv", TEST/"summary.csv",
                                            TEST/"midas_accounts.csv"]])
    p = p[p.rule.isin(OVERVIEW+["X.midas", "X.midas_ex"])]
    periods = p[p.scenario.eq("base")].pivot(index="rule", columns="window", values="cagr_pct")
    values = p[p.window.eq("test")].pivot(index="rule", columns="scenario", values="cagr_pct")
    cols = [(.764, "开发"), (.861, "验证"), (.959, "留出")]
    fig, ax, coord, rows = frame("同一信号换个资产池，费后收益改变多少？",
        "左图比较留出期的三种成本。右侧数字为各阶段基准费用下的净年化收益率，单位为 %。",
        blocks, cols, (.352, .675), "留出年化收益率（%）", height=7.45)
    bounds(ax, values[["base", "free", "stress"]].to_numpy())
    for key, y in rows:
        a, b, c = values.loc[key, ["free", "base", "stress"]]
        ax.plot([a, c], [y, y], "-", lw=1.7, color="#B5C9CB", zorder=2)
        ax.plot(a, y, "o", markersize=6.5, markeredgecolor=SECOND, markeredgewidth=1.45,
                markerfacecolor="white", zorder=3)
        ax.plot(c, y, "x", markersize=7, markeredgewidth=1.65, color=MINUS, zorder=4)
        ax.plot(b, y, "o", markersize=5.8, color=OBS, zorder=5)
        for j, ((x, _), cut) in enumerate(zip(cols, ["develop", "validate", "test"], strict=True)):
            v = periods.at[key, cut]
            text(ax, coord(x), y, signed(v, 2), 11, OBS if v > 0 else MINUS,
                 bold=j == 2, align="right")
    for x, k, color in [(.037, "○  无常规摩擦", SECOND), (.176, "●  基准成本", OBS), (.295, "×  成本加压", MINUS)]:
        label(fig, x, .068, k, 10.4, color, True)
    label(fig, .961, .068, "开发 2015–19    /    验证 2020–22    /    留出 2023–26 年一季度",
          10, MUTED, align="right")
    label(fig, .037, .025, "同一阶段各用 3 万美元。样本含空仓日，年化按 252 个交易日复利。各账户独立核算。", 9.5, MUTED)
    save(fig, out, "pools.png")


def intervals(out, ranks=False):
    if ranks:
        data = pd.read_csv(TEST/"rank_summary.csv").query('window == "test"').set_index("rule")
        blocks = [("首小时强弱排序  /  第一名减随机一只", OVERVIEW[:4]),
                  ("开盘相对成交额排序  /  前三名减随机三只", OVERVIEW[4:])]
        keys = OVERVIEW
        title = "已有一批合格标的，按信号排序还有多少增益？"
        subtitle = "同日、同一候选表，保持资金和下单数不变。圆点是择优减去随机抽取的日均差额，线段为单项 95% 区间。"
        cols = [(.77, "有选择的天数"), (.862, "择优"), (.959, "随机均值")]
        measure = "delta_bp"
    else:
        data = pd.read_csv(TEST/"test/inference.csv").query('family == "primary"').set_index("rule")
        score = pd.read_csv(TEST/"scorecard.csv").set_index("rule")
        blocks = [("公司披露", EVENTS[:5]), ("指数和股债再平衡", EVENTS[5:8]),
                  ("宏观数据和市场冲击", EVENTS[8:])]
        keys = EVENTS
        title = "事件后的可交易时段，净收益有多确定？"
        subtitle = "留出期共 11 项事件检验。圆点是含空仓日的日均净收益，线段为单项 95% 区间。右侧两列为累计收益率。"
        cols = [(.757, "活跃日"), (.858, "净收益 %"), (.959, "加压后 %")]
        measure = "daily_bp"
    fig, ax, coord, rows = frame(title, subtitle, blocks, cols, (.339, .655),
            "日均差额（bp）" if ranks else "日均净收益（bp）", height=6.4 if ranks else 7.3)
    bounds(ax, data.loc[keys, ["low_bp", "high_bp"]].values)
    for name, y in rows:
        t = data.loc[name]
        ax.plot([t.low_bp, t.high_bp], [y, y], color=MID, lw=2.2, solid_capstyle="round", zorder=3)
        ax.plot(t[measure], y, "o", color=OBS if t[measure] > 0 else MINUS, markersize=6, zorder=4)
        if ranks:
            vals = (t.comparison_days, t.ranked_day_bp, t.random_day_bp)
        else:
            r = score.loc[name]
            vals = (r.active, r.test_pct, r.stress_pct)
        for j, ((x, _), value) in enumerate(zip(cols, vals, strict=True)):
            text(ax, coord(x), y, signed(value, 2) if j else str(int(value)), 11,
                 (OBS if value > 0 else MINUS) if j else INK, bold=j == 1, align="right")
    if ranks:
        label(fig, .036, .064, "最后两列均为每交易日净收益（bp）。候选数不超过买入名额时，两种方法选同一批标的。", 10, MUTED)
        label(fig, .036, .025, "按固定 3 万美元逐日估算，不复利。2023 年至 2026 年一季度，20 日区块重复抽样 20,000 次。", 9.6, MUTED)
    else:
        label(fig, .036, .064, "2023 年至 2026 年一季度，20 日区块重复抽样 20,000 次。单项区间没有校正多重比较。", 10, MUTED)
        label(fig, .036, .025, "1 bp = 0.01%。事件发生次数少时，少数交易日会显著影响均值和区间。", 9.6, MUTED)
    save(fig, out, "ranking.png" if ranks else "events.png")


def availability(out):
    x = pd.read_csv(TEST/"midas_coverage.csv")
    x = x[x.simple & x.cap_rank.ge(1)].groupby("cap_rank").sum(numeric_only=True)
    pct = x.divide(x.symbol_days, axis=0)*100
    fig = new((12.6, 5.3))
    label(fig, .036, .921, "谁能进入日内股票池？", 19, INK, True)
    label(fig, .036, .832, "用当时 SEC 普通股名单作分母，统计不同市值档的分钟行情覆盖率。每个交易日、每只股票记一次。", 11, MUTED)
    ax = fig.add_axes((.091, .23, .674, .511))
    ax.set_ylim(-2, 104)
    ax.set_xlim(.8, 10.2)
    ax.set_yticks(range(0, 101, 25), labels=[str(v)+"%" for v in range(0, 101, 25)])
    ax.set_xticks(range(1, 11))
    ax.grid(axis="y", color=GRID, lw=.8)
    ax.tick_params(pad=8, labelsize=10.5)
    for column, color, marker, name, y in [
            ("any_bars", MID, "s", "至少一根分钟线", .695),
            ("early", SECOND, "^", "开盘窗口合格", .565),
            ("minutes_ge300", OBS, "o", "至少 300 根分钟线", .435)]:
        value = pct[column]
        ax.plot(value.index, value, marker=marker, lw=2.2, ms=5.8, color=color)
        label(fig, .81, y, name, 10.7, color, True)
        label(fig, .81, y-.053, f"{value[1]:.1f}%   →   {value[10]:.1f}%", 11, INK)
    label(fig, .81, .251, "上列数字为第 1、10 档", 9.3, MUTED)
    label(fig, .428, .104, "SEC 市值分档，由小到大", 10.6, MUTED, align="center")
    label(fig, .036, .036, "2015 年至 2026 年一季度，限正常时长交易日和 1–5 个字母的代码。开盘前 5 根均有效且 15 分钟内至少 12 根。缺条可能来自交易稀疏。", 9.3, MUTED)
    save(fig, out, "coverage.png")


def persistence(out, periods=None):
    """Show every single-ETF result, marking only the ex-ante selection."""
    if periods is None:
        periods = ["develop", "validate", "test"]
    labels = {"develop": "开发  2015–19", "validate": "验证  2020–22", "test": "留出  2023–26 Q1"}
    choice = pd.read_csv(ROOT/"selection.csv").set_index("account")
    data = {}
    for w in periods:
        folder = ROOT/("test" if w == "test" else "validate")/w
        data[w] = pd.read_csv(folder/"single.csv").set_index("rule")
    limit = np.concatenate([t.cagr_pct.to_numpy() for t in data.values()])
    assert np.isfinite(limit).all()
    fig = new((12.6, 8.3 if len(periods) == 3 else 7.0))
    label(fig, .035, .949, "每次只买同一只 ETF，过去的优胜者后来怎样？", 18.5, INK, True)
    label(fig, .035, .89, "每行 39 个账户。菱形标出按开发期净夏普选定的基金，之后不再更换。其余基金只作比较。", 11, MUTED)
    floor, top, left, right = .144, .79, .205, .671
    ax = fig.add_axes((left, floor, right-left, top-floor))
    ax.set_ylim(len(GROUPS)*(len(periods)+1)-.5, -.5)
    ax.set_yticks([])
    bounds(ax, limit, .055)
    ax.grid(axis="x", lw=.65, color=GRID)
    ax.axvline(0, color=MID, lw=1.2, zorder=1)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=6, steps=[1, 2, 2.5, 5, 10]))
    ax.tick_params(pad=6, labelsize=10)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, pos: f"{x:g}%".replace("-", "−")))
    def coord(x):
        return (x-left)/(right-left)
    label(fig, .035, .816, "规则与区间", 10, MUTED, True)
    label(fig, .44, .816, "39 只基金的净年化分布", 10, MUTED, True, "center")
    for x, name in [(.752, "盈利数"), (.858, "全体中位"), (.959, "选中者")]:
        label(fig, x, .816, name, 10, MUTED, True, "right")
    for g, (code, group) in enumerate(GROUPS):
        selected = choice.at[code+".fit", "rule"]
        y = g*(len(periods)+1)
        ax.axhspan(y-.45, y+.45, xmin=coord(.032), xmax=coord(.968), color="#EAF2F3",
                   linewidth=0, clip_on=False, zorder=2)
        text(ax, coord(.04), y, code+"    "+group+"       /       固定选择  "+selected.split(".")[1],
             10.4, NAVY, True)
        for j, period in enumerate(periods):
            d = data[period]
            annual = d.loc[d.index.str.startswith(code+"."), "cagr_pct"]
            assert len(annual) == 39
            v = annual.at[selected]
            row = y+j+1
            base = np.sort(annual.drop(selected).values)
            # Deterministic short vertical staggering prevents exact ties
            # from hiding all but one datum. Only x is quantitative.
            jitter = np.resize([0., .18, -.18, .28, -.28], len(base))
            ax.scatter(base, row+jitter, s=12.8, color="#5F7790", alpha=.70, edgecolors="none", zorder=2)
            ax.scatter(v, row, marker="D", s=38, color=MINUS, edgecolors="white", linewidths=.6, zorder=3)
            text(ax, coord(.04), row, labels[period], 10.5)
            text(ax, coord(.752), row, f"{annual.gt(0.).sum()} / 39", 10.7, INK, align="right")
            text(ax, coord(.858), row, signed(annual.median(), 2)+"%", 10.8, MUTED, align="right")
            text(ax, coord(.959), row, signed(v, 2)+"%", 10.9, INK, True, "right")
    label(fig, .035, .063, "首小时同涨日直接买指定基金。各账户独立核算，含空仓日。选中者须在开发期至少有 20 个活跃日。", 9.9, MUTED)
    label(fig, .035, .026, "纵向错开只为便于识别。未触发交易的账户计 0%，未纳入盈利数。单标的无晋级资格。", 9.7, MUTED)
    save(fig, out, "selection.png")


def triples(out):
    """Same annualized scales, colour-restricted highlighting, no data-dependent pruning."""
    data = pd.read_csv(TEST/"trio_paths.csv.gz")
    selected = pd.read_csv(HOME/"trio_choice.csv").set_index("family").basket
    windows = ["develop", "validate", "test"]
    groups = [("replace", "替换   /   任意三只同涨，买其中最强者"),
              ("add", "追加   /   原三只同涨，再从六只里择强")]
    days = np.array([1258, 756, 813])
    total = data.pivot(index="basket", columns="window", values="total_pct")[windows]
    annual = np.expm1(np.log1p(total/100)*(252/days))*100
    assert annual.shape == (16279, 3) and np.isfinite(annual).all().all()
    assert annual.to_numpy().min() > -20
    fig = new((12.6, 8.15))
    label(fig, .035, .951, "换三只基金，开发期的盈利延续到了留出期吗？", 18.5, INK, True)
    label(fig, .035, .891, "每个点是一份名单。横轴为 2015–2019 年费后净年化，纵轴为 2023 年至 2026 年一季度净年化。", 11.3, MUTED)
    for j, (mode, title) in enumerate(groups):
        x = .075+.493*j
        z = annual.loc[annual.index.str.startswith(mode+".")]
        a = fig.add_axes([x, .177, .393, .607])
        a.set_aspect("equal")
        for axis in (a.xaxis, a.yaxis):
            axis.set_major_formatter(FuncFormatter(lambda v, p: f"{v:g}%".replace("-", "−")))
            axis.set_ticks([-10, -5, 0, 5, 10])
        a.set_xlim(-14, 11)
        a.set_ylim(-14, 11)
        assert z[["develop", "test"]].min().min() > -14 and z[["develop", "test"]].max().max() < 11
        a.grid(color=GRID, lw=.5)
        a.tick_params(labelsize=9.4, pad=5)
        a.axhline(0, color=MID, lw=1.1)
        a.axvline(0, color=MID, lw=1.1)
        a.plot([-14, 11], [-14, 11], ls=(0, (3, 3)), color=MID, lw=.8)
        a.set_axisbelow(True)
        positive = z.gt(0.).all(axis=1)
        assert positive.sum() == (14 if mode == "replace" else 0)
        a.scatter(z.develop, z.test, s=5.8, alpha=.18, color="#426386", edgecolors="none", zorder=2)
        if positive.any():
            good = z.loc[positive]
            a.scatter(good.develop, good.test, s=29, color=OBS, edgecolors="white", lw=.38, zorder=4)
        choice = z.loc[selected.at[mode]]
        a.scatter(choice.develop, choice.test, marker="D", s=69, color=MINUS,
                  edgecolors="white", lw=1., zorder=5)
        label(fig, x-.027, .824, title, 11.8, INK, True)
        label(fig, x+.393, .824, f"{len(z):,} 种", 11.0, NAVY, True, "right")
        counts = 0
        for posx, posy, description in [(False, True, "留出转盈"), (True, True, "两段均赚"),
                                       (False, False, "两段均亏"), (True, False, "留出转亏")]:
            yes = (z.develop.gt(0) == posx) & (z.test.gt(0) == posy)
            n = yes.sum()
            counts += int(n)
            a.text(10.55 if posx else -13.6, 9.72 if posy else -12.64,
                   f"{description}   {n:,}", color=INK, fontsize=10.4,
                   fontproperties=letter(True), ha="right" if posx else "left", va="center",
                   bbox=dict(facecolor="white", alpha=.85, edgecolor="none", pad=1.8))
        assert counts == len(z)
    label(fig, .035, .09, "绿色圆点   开发、验证和留出三段均盈利的 14 组", 10.8, OBS, True)
    label(fig, .508, .09, "棕色菱形   按开发期净夏普选定的名单", 10.8, MINUS, True)
    label(fig, .035, .039, "斜虚线表示两段净年化相同。四角数字只比较开发和留出。验证期为 2020–2022 年。各名单共享成分，校正时保留同日相关性。", 10, MUTED)
    save(fig, out, "triples.png")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    options = cli.parse_args()
    paths(options.out)
    pools(options.out)
    intervals(options.out)
    intervals(options.out, ranks=True)
    availability(options.out)
    persistence(options.out)
    triples(options.out)
