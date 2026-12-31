"""Reconcile numeric tables in the Stage 2 report against the released ledgers.

No price downloads, broker services, third-party packages or strategy imports.
Use Python 3.12+ with -I -S, optionally passing another copy of README.md.
This checks the reported figures, not the truth of the underlying market data.
"""

import argparse
import csv
import gzip
import io
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
PHASES = ("develop", "validate", "test")
LONG = ("earlier", *PHASES)
SEASONS = (*LONG, "summer", "later")
NUMBER = re.compile(r"[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")


@lru_cache(maxsize=None)
def source(name):
    if name in ("pool_accounting", "start_dates"):
        # These summaries are generated on demand from the shipping CSVs.
        out = subprocess.check_output([sys.executable, "-I", "-S", str(HERE / (name + ".py"))])
        return list(csv.DictReader(io.StringIO(out.decode("utf-8"))))
    zipped = name.endswith(".gz")
    group = "validate" if name.startswith("validate/") else "test"
    path = HERE / "results" / group / (name if zipped else name + ".csv")
    with (gzip.open if zipped else open)(path, "rt", encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def subset(name, **filters):
    return [row for row in source(name)
            if all(row[column] == str(value) for column, value in filters.items())]


def one(name, **filters):
    rows = subset(name, **filters)
    if len(rows) != 1:
        raise ValueError(f"{name} {filters}: expected one row, got {len(rows)}")
    return rows[0]


def fields(row, keys):
    return [row[k] for k in keys.split()]


def read_tables(markdown):
    tables = []
    for group in re.findall(r"(?m)(?:^\|.*\|\s*?$[\n]?){2,}", markdown):
        head, divider, *rows = group.strip().splitlines()
        if not re.fullmatch(r"[|: \-]+", divider):
            raise ValueError(f"Bad separator after {head}")
        if head.startswith("| 问题 | 主账户和对照"):
            continue  # qualitative description only
        cells = [[c.strip() for c in r.split("|")[1:-1]] for r in rows]
        if not all(len(c) == head.count("|") - 1 for c in cells):
            raise ValueError(f"Broken Markdown row under {head}")
        tables.append((head, cells))
    return tables


class Report:
    def __init__(self, path):
        self.tables = read_tables(path.read_text(encoding="utf-8"))
        self.figures = 0
        self.rows = 0
        self.checked = 0

    def table(self, header, expected, skip=1):
        head, actual = self.tables[self.checked]
        if not head.startswith("| " + header):
            raise ValueError(f"Expected {header}, got {head}")
        for (label, values), cells in zip(expected, actual, strict=True):
            tag = f"Table {self.checked + 1}, {cells[0]}"
            if label and label not in " ".join(cells[:skip]):
                raise ValueError(f"{tag}: expected {label}")
            printed = NUMBER.findall(" ".join(cells[skip:]))
            if len(values) != len(printed):
                raise ValueError(f"{tag}: {printed} versus {values}")
            for n, (shown, value) in enumerate(zip(printed, values, strict=True), 1):
                cleaned = shown.replace(",", "").replace("−", "-")
                digits = len(cleaned.partition(".")[2])
                if float(cleaned) != round(float(value), digits):
                    raise ValueError(f"{tag}, number {n}: printed {shown}, ledger {value}")
                self.figures += 1
            self.rows += 1
        self.checked += 1

    def finish(self):
        if self.checked != len(self.tables):
            raise ValueError("Unverified tables remain")
        print(f"Checked {self.figures:,} figures in {self.rows} rows of {self.checked} quantitative tables.")


def primary(out):
    rules = "B.3 B.39 M.QQQ V.SPY F.SPY X.65 X.sec N.up N.down N.break N.eps N.buy P.add P.drop P.end H.bls H.fed H.panic"
    labels = {"M.QQQ": "换月买 QQQ", "V.SPY": "SPY 波动带", "F.SPY": "议息前买 SPY"}
    metrics = "develop_pct validation_pct test_pct stress_pct stress_late_pct ex_five_pct"
    out.table("规则 | 开发", [(labels.get(r, r), fields(one("scorecard", rule=r), metrics))
                            for r in rules.split()])
    contrasts = [("N.up", "N.up"), ("B.3", "B.3"), ("换月", "M.QQQ"),
                 ("12 只", "B.12 vs B.3"), ("39 只", "B.39 vs B.3"), ("申报股", "X.sec vs X.65")]
    out.table("813 个交易日", [(lab, fields(one("joint_inference", block=20, rule=r),
                                           "daily_bp lower_bp upper_bp")) for lab, r in contrasts])
    rows = []
    for r in ("B.39", "M.core", "V.fit", "F.core", "X.100"):
        v = one("trio_bridge", rule=r)
        values = [v["old_entire_pct"], v["start"][:4], v["days"], v["old_overlap_pct"],
                  v["new_reference_pct"]]
        if r == "B.39":
            values.append(r.split(".")[1])
        rows.append((v["prior"], [*values, v["new_overlap_pct"]]))
    out.table("原规则 → 复测", rows)
    out.table("窗口和账户", [(r["rule"], fields(r, "both changed_ahead changed move_bp weight_bp "
                                             "unpaired_gross_bp cost_bp net_bp"))
                            for r in source("pool_accounting")])


def funds(out):
    core = "replace.IWM-QQQ-SPY"
    tape = {(r["basket"], r["window"]): r for r in source("trio_paths.csv.gz")}
    baskets = {b for b, w in tape if w == "test"}
    if len(tape) != len(baskets) * len(PHASES):
        raise ValueError("Roster windows are incomplete")
    rows = []
    chosen = []
    for branch, label in (("replace", "任意三只"), ("add", "另加三只")):
        group = [b for b in baskets if b.startswith(branch + ".")]

        def across(key):
            return sum(all(float(tape[b, w][key]) > 0 for w in PHASES) for b in group)

        returns = [float(tape[b, "test"]["total_pct"]) for b in group]
        base = float(tape[core, "test"]["total_pct"])
        rows.append((label, [len(group), sum(x > 0 for x in returns), sum(x > base for x in returns),
                             across("total_pct"), across("stress_total_pct"), across("ex_five_pct")]))
        chosen.append(max(group, key=lambda b: float(tape[b, "develop"]["sharpe"])))
        chosen.append(max(group, key=lambda b: float(tape[b, "test"]["total_pct"])))
    out.table("补测方案", rows)
    rows = []
    for b in [core, *chosen[::2], *chosen[1::2]]:
        values = [tape[b, w]["total_pct"] for w in PHASES]
        rows.append((b.split(".")[1].replace("-", "、"), [*values, tape[b, "test"]["stress_late_total_pct"]]))
    out.table("如何选定", rows, skip=2)
    rows = []
    for r, label in zip("B.3 B.39 B.liquid B.all M.alt3 M.alt9 F.alt3 F.alt9".split(),
                        ("核心 3", "固定 39", "前 36", "所有合格者", "换月前 3", "换月前 9", "议息前 3", "议息前 9"), strict=True):
        cases = [(w, "normal", "base") for w in PHASES]
        cases += [("test", "normal", "stress"), ("test", "uniform", "base"), ("test", "uniform", "stress")]
        rows.append((label, [one("rolling_summary", window=w, rule=r, tier=t, scenario=c)["total_pct"]
                             for w, t, c in cases]))
    out.table("组合 | 开发", rows)
    rows = []
    for r, label in zip(("B.3", "B.39", "B.liquid", "B.all"), ("核心", "固定", "月初", "全体"), strict=True):
        pick, draw = [one("breadth_summary", window="test", tier="normal", rule=k) for k in (r, r + ".random")]
        rows.append((label, [*fields(pick, "day_gross_bp day_cost_bp day_net_bp"), draw["day_net_bp"]]))
    out.table("候选池 | 择强", rows)


def stocks(out):
    rows = []
    reranked = (("N.up", "member"), ("N.up", "outside"), ("N.up", "union"),
                ("N.break", "member"), ("N.break", "outside"), ("X.sec", "thin"))
    for rule, pool in reranked:
        base = [one("rerank_summary", window=w, rule=rule, pool=pool, scenario="base") for w in LONG]
        stress = one("rerank_summary", window="test", rule=rule, pool=pool, scenario="stress_late")
        rows.append((rule, [*(v["total_pct"] for v in base), stress["total_pct"], base[-1]["ex_five_pct"]]))
    out.table("规则与范围 | 2012", rows)
    cases = (("N.up", "original"), ("N.up", "union"), ("N.break", "outside"), ("X.sec", "thin"))
    rows = []
    for (r, p), label in zip(cases, ("原池", "两档", "非标普", "低成交额"), strict=True):
        base = [one("joint_summary", window="test", rule=r, pool=p, side_bp=10, capital=q)
                for q in (3000, 10000, 30000, 100000)]
        stress = [one("joint_summary", window="test", rule=r, pool=p, side_bp=c, capital=30000)
                  for c in (15, 40)]
        rows.append((label, [*(v["total_pct"] for v in base), base[2]["ex_five_pct"],
                             *(v["total_pct"] for v in stress)]))
    out.table("规则与名单 | 3", rows)
    out.table("规则与范围 | 成交", [(r, fields(one("turnover_summary", rule=r, pool=p, subset="complete"),
                                           "trades pairs matched_usd first_usd unmatched_usd qty12 qty60"))
                                for r, p in cases])
    rows = []
    clocks = [(1, 1, "base"), (1, 5, "base"), (5, 1, "base"), (5, 5, "base"), (5, 5, "stress")]
    orders = (*cases[:2], ("N.down", "original"), cases[2], ("X.sec", "original"), cases[3])
    for (r, p), label in zip(orders, ("高开", "合并池", "低开", "标普外", "一般突破", "低成交额"), strict=True):
        rows.append((label, [one("resolution_summary", rule=r, pool=p, window="test",
                                 signal=s, execution=e, scenario=c)["total_pct"] for s, e, c in clocks]))
    out.table("留出期累计净收益 | 1", rows)
    rows = []
    for p, label in (("original", "原池"), ("thin", "低成交额"), ("union", "两档")):
        m = [one("material_summary", rule="C.public", pool=p, window=w, scenario="base") for w in SEASONS]
        totals = [v["total_pct"] for v in m]
        totals.insert(len(LONG), m[3]["trades"])
        rows.append((label, totals))
    out.table("C.public 的范围", rows)
    rows = []
    for s, label in (("top", "最高"), ("bottom", "最低"), ("other", "其余")):
        a, b = [one("case_print_summary", subset=s, source=k) for k in ("single", "four")]
        rows.append((label, [*fields(b, "orders original_usd"), a["pairs"],
                             *fields(b, "pairs qty12 qty60 first_usd last_usd stress_usd")]))
    out.table("选定月份的持仓", rows)


def disclosures(out):
    rows = []
    for level, label in (("low", "低于"), ("medium", "不足"), ("high", "至少")):
        vals = [one(w + "/regimes.csv.gz", rule="N.up", window=w, dimension="vol", level=level)
                for w in ("validate", "test")]
        rows.append((label, [v for a in vals for v in fields(a, "active sessions daily_bp")]))
    out.table("N.up 此前波动率", rows)
    events = (("N.up", "高开"), ("N.down", "低开"), ("N.break", "放量突破"))
    out.table("主留出，基准成本", [(label, fields(one("component_summary", window="test", rule=r,
                                                    scenario="base"),
                                              "rank_bp draw_bp net_difference_bp low_bp high_bp holm"))
                               for r, label in events])
    rows = []
    for label, mode, scenario, metric in (("原信号", "original", "base", "total_pct"),
                                          ("严格", "hour", "base", "total_pct"),
                                          ("再加压", "hour", "stress_late", "total_pct"),
                                          ("再去五日", "hour", "stress_late", "ex_five_pct")):
        rows.append((label, [one("availability_summary", rule="N.up", window=w,
                                 mode=mode, scenario=scenario)[metric] for w in SEASONS]))
    out.table("高开延续 N.up", rows)
    rows = []
    for r in ("N.up", "N.down", "N.break", "X.65", "X.sec"):
        rows.append((r, [one(w + "_summary", rule=r, scenario=c)["total_pct"]
                         for w in ("summer", "later") for c in ("base", "stress_late")]))
    out.table("规则 | 7", rows)
    rows = []
    for w in ("summer", "later"):
        for r, lab in events[:2]:
            names = ("full", "first_week", "remainder") if (w, r) == ("summer", "N.down") else ("full",)
            for s in names:
                v = [one("season_comparison", rule=r, subset=s, window=w, clock=t, match="all_clocks")
                     for t in (16, 20, 25)]
                rows.append((lab, [*fields(v[1], "paired orders"), *(q["first_usd"] for q in v),
                                   v[1]["stress_usd"]]))
    out.table("规则与日期", rows)
    rows = []
    for w, label in zip(SEASONS, ("2012", "开发", "验证", "留出", "2026", "9 月"), strict=True):
        s = subset("edges_summary", rule="N.up", window=w)
        original = {r["scenario"]: r for r in s if r["change"] == "original"}
        spread = []
        for c in ("base", "stress_late"):
            trials = [float(r["total_pct"]) for r in s if r["change"] != "original" and r["scenario"] == c]
            if len(trials) != 8:
                raise ValueError(f"{w}: expected eight neighbours")
            spread.extend([min(trials), max(trials)])
        rows.append((label, [original["base"]["total_pct"], *spread, original["stress_late"]["ex_five_pct"]]))
    out.table("窗口 | 原基准", rows)
    tokyo = (("X.prime", "Prime"), ("X.turnover", "三板"), ("X.june", "两榜"),
             ("X.all", "四位"), ("N.up.june", "两榜"), ("N.up.all", "全部"))
    out.table("东京 09", [(label, fields(one("direct_jp_summary", rule=r, window="morning", scenario="base"),
                                     "trades signals total_pct ex_top_pct ex_five_pct")) for r, label in tokyo])


def execution(out):
    rules = "N.up N.break B.3 B.39 M.QQQ X.65 X.sec P.add H.fed"
    metrics = ("close_dd_pct observed_dd_pct worst_close_pct worst_observation_pct "
               "down_1pct positive_close_after_1pct coverage_pct")
    out.table("规则 | 日末最大回撤", [(r, fields(one("mark_risk", window="test", rule=r), metrics))
                                  for r in rules.split()])
    rows = []
    for cohort, clock, label in (("core", "B", "核心"), ("march_extra", "B", "额外"), ("fixed65", "X", "原 65")):
        v = one("nbbo_costs", when="both", clock=clock, cohort=cohort, seconds=0)
        rows.append((label, fields(v, "eligible pairs both_ok total_bp_p50 total_bp_p90")))
    for p, label in (("original", "原申报"), ("thin", "较低")):
        v = one("nbbo_events", when="both", pool=p, signal="shock", seconds=0)
        rows.append((label, fields(v, "quoted planned both_ok total_bp_p50 total_bp_p90")))
    out.table("名单与时钟", rows)
    rows = []
    for size, lab in (("missing", "没有"), ("small", "整分钟量不足"),
                      ("minute", "前 12 秒不足"), ("prompt", "前 12 秒都够")):
        v = one("depth_display", when="both", pool="original", signal="shock", size_code=size, seconds=0)
        rows.append((lab, fields(v, "pairs visible within8 within20")))
    out.table("场外报告覆盖", rows)
    rows = []
    for r, label in (("B.3", "3 只"), ("B.39", "39 只"), ("M.QQQ", "QQQ"),
                     ("M.core", "三只等额"), ("F.SPY", "议息")):
        signal = "pooled" if r.startswith("B.") else "calendar"
        original, late = [one("venues_summary", period="extension", signal=signal, timing=t, rule=r)
                          for t in ("pooled", "later")]
        rows.append((label, [*fields(original, "all_priced days net_full_bp stress_full_bp"),
                             late["net_full_bp"], original["net_ex_best_bp"]]))
    out.table("规则 | 原时点可计", rows)
    rules = "N.up N.break N.down B.3 B.39 M.QQQ X.sec"
    cols = "matched trades matched_usd first_usd last_usd stress_usd unmatched_usd"
    out.table("规则 | 匹配 / 原单", [(r, fields(one("four_summary", rule=r, subset="complete_exits"), cols))
                                for r in rules.split()])
    rows = []
    for r in ("B.3", "B.39", "M.QQQ", "N.break", "N.up"):
        group = [one("fill_bounds", rule=r, window=w) for w in PHASES]
        t = group[-1]
        values = [v["break_even_side_bp"] for v in group] + [t["applied_side_bp"]]
        if float(t["net_usd"]) > 0:
            values += fields(t, "min_lost_order orders min_lost_day active")
        rows.append((r if r != "M.QQQ" else "换月", values))
    out.table("规则 | 开发成本上限", rows)


def accounts(out):
    rows = []
    for r in "N.up N.break B.3 B.39 M.QQQ V.SPY F.core X.65 X.sec".split():
        v, t, s = [one("start_dates", window=w, scenario=c, rule=r, months=12)
                   for w, c in (("validate", "base"), ("test", "base"), ("test", "stress_late"))]
        rows.append((r, [*fields(v, "beat_cash starts"), *fields(t, "positive beat_cash median_pct worst_pct"),
                         s["beat_cash"]]))
    out.table("规则 | 验证领先", rows)
    rows = []
    for r in ("N.up", "B.3", "M.QQQ", "N.break"):
        hours = one("retail", rule=r)["market_hours"]
        cost = one("cash_hurdles", rule=r, window="test", scenario="base", credit_pct=0)
        limit = float(cost["fee_vs_cash"])
        amount = limit if limit > 0 else -float(cost["vs_cash_zero"])
        rows.append((r, [hours, *fields(cost, "net_zero net_99 vs_cash_99"), amount]))
    out.table("留出，3 万美元基准", rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, nargs="?", default=HERE / "README.md")
    out = Report(parser.parse_args().report)
    for check in (primary, funds, stocks, disclosures, execution, accounts):
        check(out)
    out.finish()


if __name__ == "__main__":
    main()
