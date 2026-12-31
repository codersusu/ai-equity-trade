"""Independent, no-network audit of monthly eligibility and 864 ETF paths.

Reads only the published tables, not the simulators, price archives, SEC
downloads, signal rules or cached observations.
"""
import argparse
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

from verify_extra import HOME, agree, read
from verify_stage import FEES, adjust, metrics, resample

LINK = {"B.all": "B.3", "B.liquid": "B.39", "M.alt3": "M.core", "M.alt9": "M.sector",
        "F.alt3": "F.core", "F.alt9": "F.sector"}
FIXED = {"SPY", "IWM", "QQQ"}
PARTS = ["develop", "validate", "test"]


def membership(folder):
    registry = read(HOME/"class_inputs.csv")
    assert len(registry) == 12 and (pd.to_datetime(registry.posted).dt.year == registry.year).all()
    assert registry.sha256.str.fullmatch("[0-9a-f]{64}").all()
    midas = read(HOME/"midas_inputs.csv").set_index("quarter")
    dates = read(HOME/"rolling_inputs.csv")
    base = read(HOME/"minute_audit.csv")
    assert len(dates) == len(base) == 136
    pd.testing.assert_frame_equal(dates[["month", "raw"]], base[["month", "raw"]])
    assert dates.observed.le(dates.symbols).all() and dates.captured.ge(dates.valid_rth).all()
    assert dates.panel_sha256.str.fullmatch("[0-9a-f]{64}").all()
    coverage = read(folder/"rolling_universe.csv").set_index("month")
    names = read(HOME/"rolling_funds.csv.gz")
    assert len(names) == 18536 and names.symbol.nunique() == 443
    assert not names.duplicated(["symbol", "month"]).any()
    assert set(coverage.index) == set(dates.month[1:]) == set(names.month)
    assert (names.class_year+1 == names.month.str[:4].astype(int)).all()
    month = pd.PeriodIndex(names.month, freq="M")
    assert midas.loc[(month.asfreq("Q")-3).astype(str), "last"].tolist() == names.status_date.tolist()
    assert pd.to_datetime(names.last_liquidity_day).lt(pd.to_datetime(names.month+"-01")).all()
    assert names["size"].between(16, 20).all()
    confirmed = names.decision.eq("eligible")
    assert confirmed.eq(names.position.gt(0)).all()
    assert names.loc[confirmed, "series"].str.fullmatch("S[0-9]{9}").all()
    assert names.loc[confirmed, "class_id"].str.fullmatch("C[0-9]{9}").all()
    assert not names[confirmed].duplicated(["series", "month"]).any()
    assert not names[confirmed].symbol.isin(FIXED).any()
    assert names.loc[confirmed, "symbol"].nunique() == 175
    assert not names.loc[confirmed, "title"].str.contains(
        r"(?i)BOND|TREASUR|GOLD BULL|BULL|BEAR|INVERSE|ULTRA|T-BILL|[0-9]+X\b|SHORT\s|CALL|OPTION").any()
    funds = read(HOME/"etf_inputs.csv")
    all_funds = set(funds.loc[funds.group.ne("reference"), "symbol"])
    # The input table also carries non-equity observations. Use the
    # published equity-only 39 x four single-name rule list instead.
    singles = read(folder/"single_paths.csv")
    fixed = set(singles.rule.str.split(".").str[-1])
    assert len(fixed) == 39 and fixed == all_funds
    expected = {}
    previous = set()
    for m, z in names.groupby("month"):
        status = coverage.loc[m]
        assert status.liquid == len(z)
        assert set(z.midas_etfs) == {status.registered}
        for decision in names.decision.unique():
            assert status[decision] == z.decision.eq(decision).sum()
        roster = z[z.decision == "eligible"].sort_values("position")
        assert list(roster.position) == list(range(1, len(roster)+1))
        codes = set(roster.symbol)
        assert status.additions == len(codes-previous) and status.departures == len(previous-codes)
        expected[m] = roster.symbol.tolist()
        previous = codes
    for z in dates.itertuples():
        items = sorted(set(expected.get(z.month, [])) | fixed)
        assert z.symbols == len(items)
        assert hashlib.sha256("\n".join(items).encode()).hexdigest() == z.sample_sha256
    return expected, fixed


def validate_chronology(root, names, fixed):
    folder = root/"test"
    coverage = read(folder/"rolling_clocks.csv.gz")
    assert not coverage.duplicated(["date", "rule"]).any()
    assert set(coverage.rule) == set(LINK) | set(LINK.values())
    assert coverage.target.ge(coverage.available).all()
    active = coverage.rule.str.startswith("B.")
    assert coverage.loc[active, "plans"].eq(1).all()
    assert coverage.loc[~active, "plans"].eq(coverage[~active].available).all()
    for candidate, anchor in LINK.items():
        assert set(coverage.loc[coverage.rule.eq(candidate), "date"]) == set(
                   coverage.loc[coverage.rule.eq(anchor), "date"])
        if candidate.startswith("B."):
            rows = coverage[coverage.rule.eq(candidate)]
            actual = [len(names[stamp[:7]])+3 for stamp in rows.date]
            if candidate == "B.liquid":
                actual = np.minimum(actual, 39)
            agree(rows.target, actual)
    trades = read(folder/"rolling_trades.csv.gz")
    missed = read(folder/"rolling_missed.csv")
    planned = pd.concat([trades, missed], ignore_index=True)
    assert set(planned.rule) == set(LINK)
    assert not planned.duplicated(["rule", "date", "symbol"]).any()
    per = planned.groupby(["rule", "date"]).size()
    expected = coverage[coverage.rule.isin(LINK)].set_index(["rule", "date"]).plans
    assert per.index.isin(expected.index).all()
    agree(per.reindex(expected.index, fill_value=0.), expected)
    for rule, month, symbol in zip(planned.rule, planned.date.str[:7], planned.symbol, strict=True):
        roster = names[month]
        if rule.startswith("B."):
            assert symbol in FIXED or symbol in (roster[:36] if rule == "B.liquid" else roster)
        else:
            assert symbol in roster[:int(rule[-1])]
    assert trades.beyond_39.eq(~trades.symbol.isin(fixed)).all()
    assert trades.qty.eq(trades.requested).all() and trades.qty.gt(0).all()
    assert trades.exit_min.between(trades.exit_plan, 390).all()
    assert trades.outage.eq(trades.exit_min.eq(390)).all()
    assert trades.entry_min.eq(np.where(trades.rule.str.startswith("B."), 61, 5)).all()
    assert trades.exit_plan.eq(trades.rule.str[0].map({"B": 386, "M": 385, "F": 260})).all()
    agree(trades.gross-trades[FEES].sum(axis=1), trades.pnl)
    agree(trades.slip, trades.spread)
    assert trades.identity.isin(["ETF", "Stock", "missing"]).all()
    return trades, missed


def totals(root, trades, missed):
    folder = root/"test"
    daily = read(folder/"rolling_daily.csv.gz").set_index("date")
    grid = read(folder/"rolling_summary.csv")
    overlap = read(folder/"rolling_overlap.csv")
    attribution = read(folder/"rolling_cohorts.csv")
    assert len(attribution) == 72 and not attribution.duplicated(["rule", "window", "condition"]).any()
    assert len(overlap) == 18 and not overlap.duplicated(["rule", "window"]).any()
    assert overlap[["decision_hash", "exact_ticket", "exact_returns"]].eq(1).all().all()
    assert len(grid) == 864 and not grid.duplicated(["window", "rule", "tier", "scenario"]).any()
    assert not daily.index.duplicated().any()
    assert set(grid.rule) == set(LINK) | set(LINK.values())
    test = {}
    for w in PARTS:
        main = root/("validate" if w != "test" else "test")/w
        old = read(main/"daily.csv.gz").set_index("date")
        original = read(main/"trades.csv.gz")
        m = read(main/"missed.csv.gz")
        x = daily[daily.window.eq(w)].drop(columns="window")
        assert old.index.equals(x.index)
        x.index = pd.to_datetime(x.index)
        values = grid[grid.window.eq(w)].copy()
        values.index = values.rule+"/"+values.tier+"/"+values.scenario
        metrics(x, values)
        for rule in grid.rule.unique():
            agree(x[rule+"/normal/free"], x[rule+"/uniform/free"])
        for c in overlap[overlap.window.eq(w)].itertuples():
            assert c.paths == 12 and c.rule in LINK.values()
            assert c.missed == m.rule.eq(c.rule).sum() and c.trades == original.rule.eq(c.rule).sum()
            for case in values.scenario.unique():
                agree(old[c.rule+"/"+case], x[c.rule+"/normal/"+case], 1e-12)
        for name, reference in LINK.items():
            idx = name+"/normal/base"
            v = values.loc[idx]
            t = trades[trades.window.eq(w) & trades.rule.eq(name)]
            assert len(t) == v.trades and t.date.nunique() == v.active
            assert v.missed == (missed.window.eq(w) & missed.rule.eq(name)).sum()
            r = x[idx]
            cash = (1+r).cumprod().shift(1, fill_value=1.)*30_000
            pnl = t.groupby("date").pnl.sum()
            pnl.index = pd.to_datetime(pnl.index)
            agree(cash*r, pnl.reindex(r.index, fill_value=0.), 1e-5)
            agree(t.contribution*cash.loc[pd.to_datetime(t.date)].values, t.pnl)
            cohorts = attribution[attribution.window.eq(w) & attribution.rule.eq(name)].set_index("condition")
            for key, mask in [("new", t.beyond_39.eq(1)), ("original", t.beyond_39.eq(0)),
                              ("non_etf", t.identity.ne("ETF")), ("outside_final", t.absent_final.eq(1))]:
                part = t[mask]
                remove = part.groupby("date").contribution.sum()
                remove.index = pd.to_datetime(remove.index)
                ex = 100*((1+r-remove.reindex(r.index, fill_value=0.)).prod()-1)
                agree(cohorts.loc[key, ["subset", "symbols", "pnl", "ex_pct"]].to_numpy(dtype=float),
                      [len(part), part.symbol.nunique(), part.pnl.sum(), ex])
            if w == "test":
                test[name] = r
                test[name+" vs "+reference] = r-x[reference+"/normal/base"]
    report = read(folder/"rolling_inference.csv")
    assert set(report.rule) == set(test) and len(report) == 12
    series = np.column_stack([test[k] for k in report.rule])
    agree(report.daily_bp, 1e4*series.mean(axis=0))
    for block, p in ((20, "p"), (5, "p5"), (60, "p60")):
        observed, bands = resample(series, block)
        agree(report[p], observed, 1e-10)
        agree(report[p+"_holm"], adjust(observed))
        if block == 20:
            agree(bands.T, report[["low_bp", "high_bp"]])


def verify(root):
    if not __debug__:
        raise RuntimeError("Run without -O")
    sets, fixed = membership(root/"test")
    trades, missed = validate_chronology(root, sets, fixed)
    totals(root, trades, missed)
    print("Verified monthly ETF rosters, decisions, 864 paths and 12 comparisons")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
