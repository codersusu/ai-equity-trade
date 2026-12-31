"""Independent arithmetic and clock checks for earlier and later windows.

Uses only the published inputs and ledgers. Deliberately separate from
the simulators, time-zone conversion code, panel readers and caches.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from verify_extra import HOME, agree, read
from verify_stage import FEES, adjust, metrics, resample, returns


def historical(root):
    folder = root/"test"
    assert len(read(HOME/"earlier_sec.csv")) == 14
    refs = read(HOME/"earlier_minutes.csv")
    audit = read(HOME/"earlier_audit.csv")
    assert len(audit) == len(refs) == 36 and audit.month.is_unique
    assert (refs.file.str.slice(5, 12) == audit.month).all()
    assert (audit.checks >= 4*audit.sessions).all()
    assert refs.sha256.str.fullmatch("[0-9a-f]{64}").all()
    overlap = read(folder/"earlier_replay.csv")
    assert len(overlap) == 18 and overlap.rule.is_unique
    assert overlap.scenarios.eq(12).all()
    assert overlap[["exact_selections", "exact_fills"]].eq(1).all().all()
    old = root/"validate/develop"
    trades = read(old/"trades.csv.gz")
    misses = read(old/"missed.csv.gz")
    for x in overlap.itertuples():
        def count(t):
            return (t.date.str.startswith("2015-") & t.rule.eq(x.rule)).sum()
        assert count(trades) == x.trades and count(misses)+x.trades == x.decisions
    paths = returns(folder, "earlier_daily.csv.gz")
    grid = read(folder/"earlier_summary.csv")
    assert len(grid) == (18+5)*12
    grid.index = grid.rule+"/"+grid.lag.astype(str)+"/"+grid.scenario
    metrics(paths, grid)
    assert set(paths.index.year) == {2012, 2013, 2014}
    t = read(folder/"earlier_trades.csv.gz")
    m = read(folder/"earlier_missed.csv")
    assert t.qty.eq(t.requested).all() and t.qty.gt(0).all()
    assert t.entry_plan.eq(t.decide+1).all() and t.entry_plan.eq(t.entry_min).all()
    assert t.exit_min.between(t.exit_plan, 390).all()
    assert t.exit_min.eq(390).eq(t.outage.eq(1)).all()
    agree(t.gross-t[FEES].sum(axis=1), t.pnl)
    agree(t.slip, t.spread)
    assert not pd.concat([x[["rule", "lag", "date", "symbol"]] for x in [t, m]]).duplicated().any()
    annual = read(folder/"earlier_years.csv")
    for x in grid[grid.scenario.eq("base")].itertuples():
        k = f"{x.rule}/{x.lag}/base"
        trades = t[t.rule.eq(x.rule) & t.lag.eq(x.lag)]
        assert len(trades) == x.trades and trades.date.nunique() == x.active
        assert (m.rule.eq(x.rule) & m.lag.eq(x.lag)).sum() == x.missed
        r = paths[k]
        account = (1+r).cumprod().shift(1, fill_value=1.)*30_000
        pnl = trades.groupby("date").pnl.sum()
        pnl.index = pd.DatetimeIndex(pnl.index)
        agree(pnl.reindex(r.index, fill_value=0.), account*r, .00001)
        agree(trades.pnl, trades.contribution*account.loc[pd.to_datetime(trades.date)].values)
        sample = annual[annual.rule.eq(x.rule) & annual.lag.eq(x.lag)].set_index("level").sort_index()
        assert list(sample.index) == [2012, 2013, 2014]
        agree(sample.total_pct, ((1+r).groupby(r.index.year).prod()-1)*100)
    calls = read(folder/"earlier_inference.csv")
    assert set(calls.rule) == set(overlap.rule) and len(calls) == 18
    daily = paths[[k+"/0/base" for k in calls.rule]].to_numpy()
    agree(daily.mean(0)*10000, calls.daily_bp)
    for block, p in ((20, "p"), (5, "p5"), (60, "p60")):
        observed, interval = resample(daily, block)
        agree(calls[p], observed, 1e-10)
        agree(calls[p+"_holm"], adjust(observed))
        if block == 20:
            agree(interval.T, calls[["low_bp", "high_bp"]])
    print("2015 overlap and earlier clocks, portfolio and 18 tests verified")


def recent(root):
    folder = root/"test"
    refs = read(HOME/"later_inputs.csv")
    assert len(refs) == 6 and refs.group.is_unique
    assert refs.sha256.str.fullmatch("[0-9a-f]{64}").all()
    assert refs.reduced.str.fullmatch("[0-9a-f]{64}").all()
    quality = read(folder/"later_quality.csv").iloc[0]
    assert quality.crc_ok == 6559 and quality.tickers == 6556
    assert 0 < quality.used <= quality.in_scope_rows <= quality.rows
    t, s, d, m, o, coverage = [read(folder/("later_"+f)) for f in [
        "trades.csv.gz", "summary.csv", "daily.csv.gz", "missed.csv", "orders.csv", "coverage.csv"]]
    keys = ["rule", "scenario"]
    order_key = ["rule", "date", "symbol"]
    assert s.rule.nunique() == 5 and s.scenario.nunique() == 8 and len(s) == 40
    assert set(s.rule) == {"X.65", "X.sec", "N.up", "N.down", "N.break"}
    assert not s.duplicated(keys).any() and not o.duplicated(order_key).any()
    assert coverage.date.is_unique and len(coverage) == 78
    assert set(o.date).issubset(coverage.date)
    expected = o.date.lt("2026-11-01")
    assert expected.eq(o.quarter.eq("2026q2")).all()
    assert o.rule.str.startswith("N.").le(o.event.notna()).all()
    assert o.groupby(["rule", "date"]).size().max() <= 3
    for name in s.rule.unique():
        count = o[o.rule.eq(name)].groupby("date").size().reindex(coverage.date, fill_value=0)
        agree(count, coverage[name].clip(upper=3))
    assert t.entry.eq(np.where(t.scenario.str.contains("late"), 25, 20)).all()
    assert t.qty.gt(0).all() and t[FEES].ge(0.).all().all()
    agree(t.gross-t[FEES].sum(axis=1), t.pnl, .00001)
    assert t.loc[t.scenario.eq("free"), ["commission", "regulatory", "spread", "slip"]].eq(0).all().all()
    for x in s.itertuples():
        def only(q):
            return q[q.rule.eq(x.rule) & q.scenario.eq(x.scenario)]
        rows = only(d).set_index("date").sort_index()
        sub = only(t)
        missing = only(m)
        assert len(rows) == x.sessions == 79 and rows.index.is_unique
        assert rows.index.min() == "2026-09-01" and rows.index.max() == "2026-12-22"
        assert set(rows.index)-set(coverage.date) == {"2026-11-27"}
        assert len(sub) == x.trades and len(missing) == x.missed and x.trades+x.missed == x.signals
        assert sub.outage.sum() == x.unresolved and sub.date.nunique() == x.active
        orders = pd.concat([g[order_key] for g in [sub, missing]])
        assert not orders.duplicated().any()
        assert set(map(tuple, orders.values)) == set(map(tuple, o.loc[o.rule.eq(x.rule), order_key].values))
        nav = 10000 if x.scenario == "10k" else 30000
        pnl = sub.groupby("date").pnl.sum().reindex(rows.index, fill_value=0.)
        agree(rows.nav, nav+pnl.cumsum().shift(1, fill_value=0.))
        assert rows.settled.ge(0).all() and (rows.settled <= rows.nav+1.e-7).all()
        agree(rows.pnl, pnl)
        agree(rows.ret, pnl/rows.nav)
        agree(sub.contribution, sub.pnl/rows.nav.loc[sub.date].values)
        wealth = np.cumprod(np.r_[1., 1.+rows.ret])
        agree(x.net_usd, pnl.sum())
        agree(x.gross_usd, sub.gross.sum())
        agree(x.max_dd_pct, 100*(wealth/np.maximum.accumulate(wealth)-1).min())
        agree(x.total_pct, (wealth[-1]-1)*100)
        for k, expect in [(1, x.ex_top_pct), (5, x.ex_five_pct)]:
            agree(100*((1+rows.ret.sort_values().iloc[:-k]).prod()-1), expect)
    print("Later period dates, selection counts and 40 ledger paths verified")


def documents(root, sample):
    ids = ["cik", "accession"]
    folder = root/"test"
    ref = read(HOME/f"release_{sample}_inputs.csv.gz")
    info = read(folder/f"release_{sample}.csv.gz")
    summaries = read(folder/f"release_{sample}_summary.csv")
    assert not ref.duplicated(ids).any()
    assert ref.url.eq("https://www.sec.gov/Archives/edgar/data/"+ref.cik.astype(str)+"/"+
                      ref.accession.str.replace("-", "", regex=False)+"/"+ref.accession+"-index.html").all()
    assert len(ref) == len(info[ids].drop_duplicates())
    cols = list(ref.drop(columns="url").columns)
    a = info[cols].drop_duplicates().sort_values(ids).reset_index(drop=True)
    pd.testing.assert_frame_equal(a, ref[cols].sort_values(ids).reset_index(drop=True))
    if sample == "primary":
        rows, dates = [], []
        for w in ["develop", "validate", "test"]:
            path = root/("test" if w == "test" else "validate")/w
            t = read(path/"trades.csv.gz")
            rows.append(t[t.rule.eq("N.up")])
            dates.extend(read(path/"daily.csv.gz").date)
        trades = pd.concat(rows, ignore_index=True)
        dates = ["2014-12-31"]+dates
        assert len(info) == 1718
    else:
        all_trades = read(folder/"later_trades.csv.gz")
        trades = all_trades[all_trades.rule.str.startswith("N.") & all_trades.scenario.eq("base")]
        dates = ["2026-08-31"]+sorted(read(folder/"later_daily.csv.gz").date.unique())
    keys = ["rule", "date", "symbol"]
    check = info.merge(trades, on=keys, validate="1:1", suffixes=("", "_ref"))
    assert len(info) == len(check) == len(trades) and check.accession.eq(check.event).all()
    for col in ["pnl", "net_bp", "contribution"]:
        agree(check[col], check[col+"_ref"])
    d = pd.to_datetime(info.date)
    sequence = pd.DatetimeIndex(dates)
    prev = sequence[sequence.get_indexer(d)-1]
    lo = prev+pd.Timedelta(hours=16)
    hi = d+pd.Timedelta(hours=9, minutes=15)
    assert pd.to_datetime(info.reported_et).between(lo, hi).all()
    agree(pd.to_datetime(info.detail_et).between(lo, hi), info.right_day)
    agree(info.reported_et.eq(info.detail_et), info.time_match)
    agree(info.verified, info.time_match*info.right_day*info.issuer_present*info.exact_id*info.item_202)
    for k in summaries.itertuples():
        all_rows = info[info.window.eq(k.window) & info.rule.eq(k.rule)]
        subset = {"all": all_rows, "same_morning": all_rows[all_rows.break_days.eq(0)],
                  "earlier": all_rows[all_rows.break_days.gt(0)], "long_break": all_rows[all_rows.break_days.gt(1)],
                  "unverified": all_rows[all_rows.verified.eq(0)], "no_ex99": all_rows[all_rows.ex_99.eq(0)],
                  "best_pnl": all_rows.nlargest(5, "pnl"), "worst_pnl": all_rows.nsmallest(5, "pnl"),
                  "best_weighted": all_rows.nlargest(5, "contribution"),
                  "worst_weighted": all_rows.nsmallest(5, "contribution")}[k.subset]
        agree([k.trades, k.checked, k.exhibits, k.pnl_usd, k.contribution_bp],
              [len(subset), subset.verified.sum(), subset.ex_99.sum(),
               subset.pnl.sum(), subset.contribution.sum()*10000], 1e-5)
    print("Announcement census verified", sample, len(info))


def tape(root):
    folder = root/"test"
    refs = read(HOME/"holdout_inputs.csv")
    raw = read(HOME/"holdout_sources.csv")
    pd.testing.assert_frame_equal(refs[["file", "bytes", "url"]], raw)
    groups = refs.groupby(["month", "center"]).size().unstack()
    assert len(groups) == 36 and groups["Q"].eq(4).all() and groups[["B", "D", "N"]].eq(1).all().all()
    assert refs.sha256.str.fullmatch("[0-9a-f]{64}").all()
    assert refs.panel_sha256.str.fullmatch("[0-9a-f]{64}").all()
    old = read(HOME/"print_inputs.csv").set_index("file")
    one = refs[refs.center.eq("N")].set_index("file")
    pd.testing.assert_frame_equal(old.loc[one.index, ["sha256", "rows"]], one[["sha256", "rows"]])
    keys = ["rule", "date", "symbol"]
    t = read(folder/"four_trips.csv.gz")
    report = read(folder/"four_summary.csv")
    assert len(report) == 42*6 and not report.duplicated(["rule", "subset"]).any()
    assert len(t) == 25597 and not t.duplicated(keys).any()
    core = read(folder/"test/trades.csv.gz")
    a = t.merge(core, on=keys, validate="1:1", suffixes=("", "_ref"))
    assert len(a) == len(t) == len(core)
    for k, other in [("qty", "qty_ref"), ("outage", "outage_ref"), ("original_usd", "pnl"),
                     ("original_contribution", "contribution")]:
        agree(a[k], a[other])
    prior = read(folder/"trf_same.csv.gz")
    joined = t.merge(prior, on=keys, validate="1:1", suffixes=("", "_ref"))
    assert len(joined) == len(prior) == t.outage.eq(0).sum()
    agree(joined.single_usd, joined.replaces_usd)
    agree(joined.single_entry, joined.entry_lag_ref)
    agree(joined.single_exit, joined.exit_lag_ref)
    agree(joined.single_qty12, joined.enough12_ref)
    agree(joined.single_qty60, joined.enough60_ref)
    paired = t.entry_lag.notna() & t.exit_lag.notna()
    for c in ["first_usd", "last_usd", "late_entry_usd", "late_exit_usd", "stress_usd", "gross_delta_bp"]:
        assert t[c].notna().eq(paired).all()
    assert t.single_pair.le(paired).all() and t.enough12.le(t.enough60).all()
    assert t.single_qty12.le(t.enough12).all() and t.single_qty60.le(t.enough60).all()
    assert (t.loc[paired, "stress_usd"] <= t.loc[paired, "first_usd"]).all()
    for field, single in [("entry_lag", "single_entry"), ("exit_lag", "single_exit")]:
        mask = t[single].notna()
        assert t.loc[mask, field].le(t.loc[mask, single]).all()
        assert t[field].dropna().between(0, 59).all()
    for k, group in t.groupby("rule"):
        daily = group.groupby("date").original_contribution.sum()
        complete = group[group.outage.eq(0)]
        for label, obs in [
                ("complete_exits", complete), ("unconfirmed", group[group.outage.eq(1)]),
                ("single_pair", complete[complete.single_pair.eq(1)]),
                ("added", complete[complete.single_pair.eq(0) & complete.first_usd.notna()]),
                ("best5", group[group.date.isin(daily.nlargest(5).index)]),
                ("worst5", group[group.date.isin(daily.nsmallest(5).index)])]:
            row = report[report.rule.eq(k) & report.subset.eq(label)].iloc[0]
            m = obs[obs.first_usd.notna()]
            a = obs[obs.first_usd.isna()]
            agree([row.trades, row.matched, row.unmatched, row.n_pairs, row.enough12, row.enough60],
                  [len(obs), len(m), len(a), obs.single_pair.sum(), m.enough12.sum(), m.enough60.sum()])
            agree([row.original_usd, row.unmatched_usd, row.matched_usd, row.n_usd],
                  [obs.original_usd.sum(), a.original_usd.sum(), m.original_usd.sum(min_count=1),
                   obs.single_usd.sum(min_count=1)])
            for f in ["first_usd", "last_usd", "late_entry_usd", "late_exit_usd", "stress_usd"]:
                agree(row[f], m[f].sum(min_count=1))
    print("All holdout matched and missing trade totals verified")


def verify(root):
    if not __debug__:
        raise RuntimeError("Run without -O")
    historical(root)
    recent(root)
    for sample in ["primary", "later"]:
        documents(root, sample)
    tape(root)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
