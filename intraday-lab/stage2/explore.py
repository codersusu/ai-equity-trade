"""Build a self-contained, offline reading copy from published summaries.

No scripts, fonts or data are fetched by the browser. The two optional
links in the footer lead to the research directory and the preregistration.
The explorer is presentation only. All full-precision values are in Git.
"""
import argparse
import json
from pathlib import Path
import re

import numpy as np
import pandas as pd

from scorecard import label, OBSTACLES
from pools import GROUPS

HOME = Path(__file__).resolve().parent
RESULTS = HOME/"results"
RULES = (["B.3", "B.12", "B.30", "B.39", "B.fit",
          "X.65", "X.sp", "X.100", "X.sec", "X.ex"] +
         [k+"."+p for k, s in (("M", "QQQ"), ("V", "SPY"), ("F", "SPY"))
          for p in (s, "core", "sector", "style", "industry", "overseas", "fit")] +
         ["N.up", "N.down", "N.break", "N.eps", "N.buy",
          "P.add", "P.drop", "P.end", "H.bls", "H.fed", "H.panic"])
COSTS = {
    "base": "基准成本", "stress": "成本加压", "late": "进出延迟", "stress_late": "加压并延迟",
    "zero_commission": "仅免佣金", "free": "无常规摩擦", "10k": "1 万美元本金", "historical": "历史结算",
    "half": "只成交一半", "partial": "按实际成交量限制", "outage5": "中断至少亏 5%", "stock15": "个股每侧 15 bp"}
DISPLAY = ("total_pct cagr_pct sharpe max_dd_pct net_usd active trades missed unresolved "
           "ex_five_pct ex_year_pct best_year_pct positive_complete_years net_bp "
           "gross_usd costs_usd mean_exposure_pct").split()
SINGLE = ["total_pct", "cagr_pct", "sharpe", "active", "ex_five_pct"]
STAGES = {"develop": "开发", "validate": "验证", "test": "留出"}


def values(df, cols):
    return json.loads(df[cols].to_json(orient="index", double_precision=6))


def segment(name):
    folder = RESULTS/("test" if name == "test" else "validate")
    table = pd.read_csv(folder/"summary.csv", float_precision="round_trip")
    table = table[table.window.eq(name)].copy()
    table.index = table.rule+"/"+table.scenario
    slots = [r+"/"+s for r in RULES for s in COSTS]
    assert len(slots) == 504 and set(slots) == set(table.index) and table.index.is_unique
    data = pd.read_csv(folder/name/"daily.csv.gz", index_col="date", parse_dates=True,
                       float_precision="round_trip")
    assert set(data.columns) == set(slots)
    wealth = (1.+data[slots]).cumprod()
    points = 100.*(wealth.groupby(wealth.index.to_period("M")).last()-1.)
    np.testing.assert_allclose(points.iloc[-1].to_numpy(), table.loc[slots, "total_pct"].to_numpy(), atol=1e-8)
    years = 100.*((1.+data[slots]).groupby(data.index.year).prod()-1.)
    np.testing.assert_allclose(((1.+years/100.).prod()-1.)*100., points.iloc[-1], atol=1e-8)
    singles = pd.read_csv(folder/name/"single.csv").set_index("rule")
    assert len(singles) == 156 and singles.index.is_unique
    return dict(name=STAGES[name], start=str(data.index[0].date()), end=str(data.index[-1].date()),
                sessions=len(data), metrics=values(table.loc[slots], DISPLAY),
                labels=points.index.astype(str).to_list(), monthly=points.T.round(6).values.tolist(),
                years=years.index.astype(str).to_list(), yearly=years.T.round(6).values.tolist(),
                single=values(singles, SINGLE))


def comparisons(tier="normal"):
    """Keep the post-selection experiments separate from primary admission."""
    folder = RESULTS/"test"
    outputs = {}
    manifest = (HOME/"results.sha256").read_text()

    def published(name):
        return "  test/"+name+"_summary.csv\n" in manifest

    def extract(series):
        table = series.set_index(["window", "scenario"])
        assert table.index.is_unique
        rows = {}
        for stage in STAGES:
            sub = table.loc[stage]
            row = sub.loc["base"]
            values = [float(sub.at[c, "total_pct"]) for c in ("base", "stress", "stress_late")]
            rows[stage] = [*values, float(row.ex_five_pct), int(row.trades), int(row.unresolved)]
        return rows

    if published("rolling"):
        y = pd.read_csv(folder/"rolling_summary.csv")
        y = y[y.tier.eq(tier)]
        for name, keys in [("B", ["B.3", "B.39", "B.liquid", "B.all"]),
                           ("M", ["M.core", "M.alt3", "M.sector", "M.alt9"]),
                           ("F", ["F.core", "F.alt3", "F.sector", "F.alt9"])]:
            outputs[name] = {k: extract(y[y.rule.eq(k)]) for k in keys}
    if tier != "normal":
        return outputs
    if published("capacity") and published("rerank"):
        y = pd.concat([pd.read_csv(folder/f"{stem}_summary.csv") for stem in ("capacity", "rerank")])
        keys = "original member outside thin union opening capacity combined".split()
        for name in ("N.up", "N.down", "N.break", "X.sec"):
            outputs[name] = {k: extract(y[y.rule.eq(name) & y.pool.eq(k)]) for k in keys}
    if published("material"):
        y = pd.read_csv(folder/"material_summary.csv")
        x = y[y.rule.eq("C.public")]
        outputs["C.public"] = {p: extract(x[x.pool.eq(p)]) for p in ("original", "thin", "union")}
    return outputs


def breadth():
    """Fixed-capital, same-date attribution. Keep it separate from compounded accounts."""
    manifest = (HOME/"results.sha256").read_text()
    if "  test/breadth_summary.csv\n" not in manifest:
        return {}
    source = pd.read_csv(RESULTS/"test"/"breadth_summary.csv")
    keys = ("B.3", "draw9", "draw27", "draw36", "B.39", "B.liquid", "B.all")
    result = {}
    for (stage, tier), v in source.groupby(["window", "tier"]):
        x = v.set_index("rule")
        daily = x.day_net_bp
        assert x.index.is_unique and len(x) == 11 and x.signals.nunique() == x.days.nunique() == 1
        rows = {}
        for name in keys:
            row = x.loc[name]
            alt = daily.get(name+".random", None)
            rows[name] = [float(row.day_gross_bp), float(row.day_cost_bp), float(row.day_net_bp),
                          float(row.day_net_bp-daily["B.3"]), None if alt is None else float(row.day_net_bp-alt)]
        result.setdefault(stage, {})[tier] = [int(x.signals.iloc[0]), int(x.days.iloc[0]), rows]
    return result


def sensitivity():
    """Order is fixed in advance. No performance-based sorting or tuning."""
    if "  test/edges_summary.csv\n" not in (HOME/"results.sha256").read_text():
        return {}
    base = pd.read_csv(RESULTS/"test"/"edges_summary.csv")
    data = {}
    for (name, variant), t in base.groupby(["rule", "change"], sort=False):
        table = t.set_index(["window", "scenario"])
        assert len(t) == 18 and table.index.is_unique
        data.setdefault(name, {})[variant] = {
            w: [int(row.signals), int(row.added), int(row.removed), float(row.total_pct),
                float(table.at[(w, "stress_late"), "total_pct"]),
                float(table.at[(w, "stress_late"), "ex_five_pct"])]
            for w, row in table.xs("base", level="scenario").iterrows()}
    return data


def time_grids():
    """Keep changes to signals and execution clocks independently selectable."""
    if "  test/resolution_summary.csv\n" not in (HOME/"results.sha256").read_text():
        return {}
    table = pd.read_csv(RESULTS/"test"/"resolution_summary.csv")
    key = ["window", "signal", "execution", "scenario"]
    pairs = [("test", 1, 1), ("test", 1, 5), ("test", 5, 1), ("test", 5, 5),
             ("summer", 5, 5), ("later", 5, 5)]
    data = {}
    for (name, pool), t in table.groupby(["rule", "pool"], sort=False):
        x = t.set_index(key)
        assert len(t) == 24 and x.index.is_unique
        out = []
        for pair in pairs:
            row = x.loc[(*pair, "base")]
            out.append([float(row.total_pct), int(row.trades),
                        float(x.at[(*pair, "stress_late"), "total_pct"]),
                        float(row.ex_five_pct), float(row.ex_cik_pct),
                        int(row.common), int(row.comparator), int(row.signals), int(row.unresolved)])
        data.setdefault(name, {})[pool] = out
    return data


def roster_changes():
    """Conditional counts overlap. A lost rank is distinct from a missing baseline."""
    manifest = (HOME/"results.sha256").read_text()
    if "  test/grid_failures.csv\n" not in manifest:
        return {}
    source = pd.read_csv(RESULTS/"test"/"grid_failures.csv")
    data = {}
    for (name, pool), t in source.groupby(["rule", "pool"]):
        x = t.set_index("signal")
        before, after = x.loc[1], x.loc[5]
        assert before.common == after.common
        data.setdefault(name, {})[pool] = [int(n) for n in (
            before.plans-before.common, before["rank"], after.plans-after.common,
            after.opening_history, after.daily_history)]
    return data


def stock_reports():
    """Linked evidence for the original one-minute orders in each clock comparison."""
    manifest = (HOME/"results.sha256").read_text()
    if "  test/turnover_summary.csv\n" not in manifest:
        return {}
    source = pd.read_csv(RESULTS/"test"/"turnover_summary.csv")
    output = {}
    for (name, pool), t in source.groupby(["rule", "pool"]):
        x = t.set_index("subset", verify_integrity=True)
        assert len(t) == 6
        rows = []
        for key in ("complete", "best5", "ex5", "over1", "at_most1"):
            q = x.loc[key]
            row = [int(q[c]) for c in ("trades", "pairs", "qty12", "qty60", "either0")]
            row += [None if pd.isna(q[c]) else round(float(q[c]), 2)
                    for c in ("matched_usd", "first_usd", "unmatched_usd", "cost0")]
            rows.append(row)
        output.setdefault(name, {})[pool] = rows
    return output


def retail_sizes():
    if "  test/joint_summary.csv\n" not in (HOME/"results.sha256").read_text():
        return {}
    source = pd.read_csv(RESULTS/"test"/"joint_summary.csv")
    output = {}
    for (name, pool, window), group in source.groupby(["rule", "pool", "window"]):
        x = group.set_index(["capital", "side_bp"], verify_integrity=True)
        assert len(group) == 12
        rows = []
        for cash in (3000, 10000, 30000, 100000):
            returns = [float(x.at[(cash, side), "total_pct"]) for side in (10, 15, 40)]
            r = x.loc[cash, 10]
            counts = [int(r[k]) for k in ("trades", "reduced", "high_exit", "unresolved", "missed")]
            rows.append([cash, *returns, float(r.ex_five_pct), *counts])
        output.setdefault(name, {}).setdefault(pool, {})[window] = rows
    return output


def intraday_marks():
    if "  test/mark_risk.csv\n" not in (HOME/"results.sha256").read_text():
        return {}
    data = pd.read_csv(RESULTS/"test"/"mark_risk.csv", float_precision="round_trip")
    assert len(data) == 126 and not data.duplicated(["window", "rule"]).any()
    assert set(data.window) == set(STAGES)
    assert (data.observed_dd_pct <= data.close_dd_pct+1e-6).all()
    selected = ("active complete_days coverage_pct close_dd_pct observed_dd_pct worst_close_pct "
                "worst_observation_pct worst_date worst_min worst_date_close_pct "
                "peak_day peak_min trough_day trough_min "
                "down_1pct close_down_1pct positive_close_after_1pct "
                "down_2pct close_down_2pct positive_close_after_2pct").split()
    result = {}
    for window, table in data.groupby("window"):
        assert set(table.rule) == set(RULES)
        result[window] = values(table.set_index("rule"), selected)
    return result


def missing_entries():
    if "  test/missed_evidence.csv\n" not in (HOME/"results.sha256").read_text():
        return {}
    summary = pd.read_csv(RESULTS/"test"/"fill_bounds.csv")
    trials = pd.read_csv(RESULTS/"test"/"missed_entries.csv")
    evidence = pd.read_csv(RESULTS/"test"/"missed_evidence.csv")
    grouped = trials.groupby(["window", "rule"], sort=False)
    assert len(summary) == len(grouped) == 126 and len(evidence) == 22
    result = {}
    for r in summary.itertuples():
        f = grouped.get_group((r.window, r.rule))
        assert f.target_pct.tolist() == [1, 5, 10]*2 and f.unit.tolist() == ["order"]*3+["day"]*3
        cols = ["target_pct", "omitted", "actual_pct", "expected_usd", "worst_usd",
                "worst_break_even_side_bp"]
        record = dict(base=round(r.net_usd, 2), cost=round(r.applied_side_bp, 4),
                      cap=round(r.break_even_side_bp, 4), orders=r.orders, active=r.active,
                      critical=r.min_lost_order, criticalDays=r.min_lost_day,
                      trials=json.loads(f[cols].to_json(orient="values", double_precision=4)))
        if r.window == "test" and r.min_lost_order:
            row = evidence.loc[evidence.rule.eq(r.rule) & evidence.subset.eq("highest")].iloc[0]
            assert row.orders == r.min_lost_order
            record["reports"] = [round(row.original_usd, 2), int(row.enough12), int(row.enough60)]
        result.setdefault(r.window, {})[r.rule] = record
    return result


def simultaneous():
    if "  test/joint_inference.csv\n" not in (HOME/"results.sha256").read_text():
        return {}
    frame = pd.read_csv(RESULTS/"test"/"joint_inference.csv")
    frame = frame[frame.block.eq(20)]
    assert len(frame) == 71 and (frame.days == 813).all()
    result = {k: {} for k in RULES}
    for row in frame.itertuples():
        key, _, reference = row.rule.partition(" vs ")
        assert (reference == "") == (row.family == "primary")
        assert reference not in result[key]
        result[key][reference] = [round(x, 6) for x in
                                  (row.daily_bp, row.lower_bp, row.upper_bp, row.step_down)]
    assert all("" in v for v in result.values())
    return result


def filing_choices():
    if "  test/component_summary.csv\n" not in (HOME/"results.sha256").read_text():
        return {}
    frame = pd.read_csv(RESULTS/"test"/"component_summary.csv")
    keys = ("sessions order_days slots choice_days rank_days rank_bp draw_bp net_difference_bp "
            "gap_bp drift_bp breakout_bp volume_bp rank_effect_bp low_bp high_bp holm").split()
    result = {}
    for (name, period), pair in frame.groupby(["rule", "window"], sort=False):
        x = pair.set_index("scenario", verify_integrity=True)
        assert set(x.index) == {"base", "stress_late"}
        result.setdefault(name, {})[period] = values(x, keys)
    assert len(result) == 3 and all(len(v) == 6 for v in result.values())
    return result


def overhead():
    """Zero-fee net and burden per expense dollar determine any monthly bill."""
    data = pd.read_csv(RESULTS/"test/cash_hurdles.csv", float_precision="round_trip")
    keys = ["window", "rule", "scenario", "credit_pct"]
    assert len(data) == 1134 and not data.duplicated(keys).any()
    assert set(data.rule) == set(RULES) and set(data.window) == set(STAGES)
    assert set(data.scenario) == {"base", "stress_late", "10k"}
    assert set(data.credit_pct) == {0, 50, 100}
    checks = data.net_zero-99*data.loss_per_dollar
    valid = (checks+data.principal) > 0
    assert (valid == data.net_99.notna()).all()
    np.testing.assert_allclose(checks[valid], data.net_99[valid], atol=1e-6)
    result = {}
    for r in data.itertuples():
        slot = result.setdefault(r.window, {}).setdefault(r.rule, {}).setdefault(r.scenario, {})
        slot[r.credit_pct] = [r.net_zero, r.loss_per_dollar, r.cash_earnings]
    return result


def cash_paths(view, overhead_data):
    """Compound the frozen prior-rate factors on the exact portfolio month grid."""
    data = pd.read_csv(RESULTS/"test/cash_months.csv", float_precision="round_trip")
    assert len(data) == 135 and data.month.is_unique
    result = {}
    for window, state in view.items():
        months = data.loc[data.window.eq(window)]
        assert months.month.tolist() == state["labels"] and months.sessions.sum() == state["sessions"]
        path = (months.first_100*months.rest_100).cumprod()
        reference = overhead_data[window]["B.3"]["base"][0][2]
        assert abs(30000*(path.iloc[-1]-1)-reference) < 1e-6
        result[window] = (100*(path-1)).round(8).to_list()
    return result


def start_months():
    """Keep both fresh cash scenarios on a shared grid of starts and references."""
    from start_dates import verified
    result = {}
    for row in verified():
        series = (result.setdefault(row["window"], {}).setdefault(row["rule"], {})
                  .setdefault(row["months"], {}))
        date = row["start"]
        span = series.setdefault(date, [row["end"], float(row["cash_pct"]), int(row["plans"])])
        assert span[:3] == [row["end"], float(row["cash_pct"]), int(row["plans"])]
        assert len(span) == (3 if row["scenario"] == "base" else 4)
        span.append([float(row[k]) for k in ("fresh_pct", "carried_pct", "net_usd", "costs_usd")]
                    + [int(row[k]) for k in ("trades", "unresolved")])
    assert set(result) == set(STAGES)
    for period, group in result.items():
        assert set(group) == set(RULES)
        for paths in group.values():
            assert set(paths) == {"12", "24"}
            for block in paths.values():
                assert list(block) == sorted(block) and all(len(r) == 5 for r in block.values())
    return result


def exposures():
    """Published concentration cuts, plus prior-period daily mean comparisons."""
    from market_mix import report, load, location
    result, previous = {}, None
    for window in STAGES:
        rows = load(location(window)/"regimes.csv.gz")
        holdings = load(location(window)/"concentration.csv.gz")
        table = {(r["rule"], r["dimension"], r["level"]): r for r in rows}
        assert len(table) == len(rows)
        segment = result[window] = {k: {"market": {}, "group": [], "symbol": [], "change": {}}
                                    for k in RULES}
        for r in rows:
            if r["dimension"] == "year":
                continue
            counts = [int(r[k]) for k in ("sessions", "active", "trades", "unresolved")]
            rates = [float(r[k]) for k in ("gross_bp", "daily_bp", "total_pct")]
            segment[r["rule"]]["market"][r["level"]] = counts+rates
        for r in holdings:
            fields = [r["name"], int(r["trades"]), int(r["events"])]
            metrics = [float(r[k]) for k in ("gross_usd", "net_usd", "ex_group_pct")]
            segment[r["rule"]][r["dimension"]].append(fields+metrics)
        for a in segment.values():
            assert len(a["market"]) == 5
            for kind in ("group", "symbol"):
                assert a[kind]
                a[kind].sort(key=lambda row: (-row[4], row[0]))
        if previous is not None:
            for r in report(previous, table):
                segment[r["rule"]]["change"][r["dimension"]] = [
                    r[k] for k in ("change_bp", "within_bp", "mix_bp")]
        previous = table
    return result


def triples():
    """Keep every roster, with rates in hundredths and p-value counts in 20,001."""
    data = pd.read_csv(RESULTS/"test/trio_paths.csv.gz", float_precision="round_trip")
    tests = pd.read_csv(RESULTS/"test/trio_tests.csv.gz", float_precision="round_trip")
    chosen = pd.read_csv(HOME/"trio_choice.csv")
    core = "replace.IWM-QQQ-SPY"
    ids = list(data.loc[data.window.eq("develop"), "basket"])
    assert len(set(ids)) == len(ids) == 16279 and len(tests) == 32557
    fields = ["total_pct", "stress_total_pct", "stress_late_total_pct", "ex_five_pct",
              "cheap_total_pct", "max_dd_pct", "sharpe", "trades", "missed", "unresolved"]
    panels = []
    for window in STAGES:
        t = data.loc[data.window.eq(window)].set_index("basket")
        assert t.index.is_unique and set(t.index) == set(ids)
        scaled = t.loc[ids, fields].to_numpy()*np.array([100]*7+[1]*3)
        assert np.isfinite(scaled).all()
        panels.append(np.rint(scaled).astype(int))
    level = tests.loc[tests.measure.eq("level")].set_index("basket")
    diff = tests.loc[tests.measure.eq("vs_core")].set_index("basket")
    assert set(diff.index) == set(ids)-{core}
    p = level.loc[ids, ["raw_p", "adjusted_p"]].to_numpy()*20001
    compared = diff.reindex(ids)[["daily_bp", "adjusted_p"]].fillna(0.).to_numpy()*[100, 20001]
    packed = np.column_stack([*panels, np.rint(p).astype(int), np.rint(compared).astype(int)])
    assert packed.shape == (16279, 34)
    baskets = dict(zip(ids, packed.tolist(), strict=True))
    return dict(rows=baskets, core=core, examples=chosen.set_index("family").basket.to_dict())


def payload(upto=False):
    fits = pd.read_csv(RESULTS/"selection.csv").set_index("account").symbol.to_dict()
    ids = {k: label(k, fits) for k in RULES}
    view = {s: segment(s) for s in STAGES if not upto or s != "test"}
    result = dict(rules=ids, scenarios=COSTS, views=view, fits=fits,
                  pools={name: syms for name, syms in GROUPS.items() if name != "reference"},
                  version="第二阶段" if not upto else "开发和验证预览")
    if not upto:
        result["marks"] = intraday_marks()
        if result["marks"]:
            from explore_book import ledger
            result["books"] = ledger(STAGES, RULES)
        result["overhead"] = overhead()
        result["cash"] = cash_paths(view, result["overhead"])
        result["starts"] = start_months()
        result["exposure"] = exposures()
        result["misses"] = missing_entries()
        result["comparisons"] = comparisons()
        result["uniform"] = comparisons("uniform")
        result["breadth"] = breadth()
        result["trios"] = triples()
        result["edges"] = sensitivity()
        result["grids"] = time_grids()
        if result["grids"]:
            result["stockReports"] = stock_reports()
            result["gridChanges"] = roster_changes()
        result["sizes"] = retail_sizes()
        result["joint"] = simultaneous()
        result["filings"] = filing_choices()
        src = RESULTS/"test"/"test"
        gates = pd.read_csv(src/"admission.csv").set_index("rule")
        test = pd.read_csv(src/"inference.csv").query('family == "primary"').set_index("rule")
        assert set(ids) == set(gates.index) == set(test.index)
        result["admission"] = {k: {"passed": bool(gates.at[k, "passed"]),
              "failed": [v for criterion, v in OBSTACLES.items() if not gates.at[k, criterion]],
              "holm": float(test.at[k, "p_holm"])} for k in ids}
        assert all(g["passed"] == (not g["failed"]) for g in result["admission"].values())
    return result


def create(output, revision, upto=False):
    if not re.fullmatch(r"[a-f0-9]{40}|research/intraday-lab", revision):
        raise ValueError("Provide a full commit ID or the research branch")
    data = payload(upto)
    text = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")
    html = (HOME/"explorer.html.in").read_text(encoding="utf-8")
    assert html.count("@@DATA@@") == 1
    html = html.replace("@@REVISION@@", revision).replace("@@DATA@@", text)
    if output.name in ("explorer.html.in", "explore.py") or output.suffix != ".html":
        raise ValueError("Choose a separate .html output file")
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(html, encoding="utf-8")
    print(output, output.stat().st_size, "bytes", len(data["views"]), "historical periods")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", type=Path, default=HOME/".cache"/"intraday-stage2-zh.html")
    cli.add_argument("--revision", default="research/intraday-lab")
    cli.add_argument("--upto", action="store_true", help="preview without the final test period")
    create(**vars(cli.parse_args()))
