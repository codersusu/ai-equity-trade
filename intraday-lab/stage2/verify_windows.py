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


def vintage(root):
    fields = read(root/"test/vintage_fields.csv")
    orders = read(root/"test/vintage_orders.csv")
    periods = [(7, 17, "2026-07-15", "2026-07-30", 12),
               (17, 34, "2026-08-03", "2026-08-12", 8),
               (34, 89, "2026-08-18", "2026-08-31", 10)]
    assert len(fields) == 48 and len(orders) == 15
    for frame, key in [(fields, "field"), (orders, "rule")]:
        assert not frame.duplicated(["old", "new", key]).any()
        agree(frame.older, frame.common+frame.older_only)
        agree(frame.newer, frame.common+frame.newer_only)
        assert frame[["common", "older_only", "newer_only"]].ge(0).all().all()
    for v, w, start, stop, n in periods:
        x = fields[fields.old.eq(v) & fields.new.eq(w)]
        y = orders[orders.old.eq(v) & orders.new.eq(w)]
        assert len(x) == 16 and len(y) == 5
        assert x.days.nunique() == 1 and x.days.ge(y.days.iloc[0]).all()
        assert y["first"].eq(start).all() and y["last"].eq(stop).all() and y.days.eq(n).all()
        for col in ["size_input_change", "base_price_change", "volume_change"]:
            assert y[col].between(0, y.common).all()
        assert (x.both+x.left_lost+x.right_gain <= x.common).all()
        assert (x.same+x.above_bp <= x.both).all()
        assert x[["both", "left_lost", "right_gain", "same", "above_bp"]].ge(0).all().all()
    print("Three overlaps verified, including alternative order counts")


def recent(root, sample="later"):
    folder = root/"test"
    refs = read(HOME/f"{sample}_inputs.csv")
    assert len(refs) == 6
    assert refs.sha256.str.fullmatch("[0-9a-f]{64}").all()
    assert refs.reduced.str.fullmatch("[0-9a-f]{64}").all()
    quality = read(folder/f"{sample}_quality.csv")
    assert (quality.used.gt(0) & quality.used.le(quality.in_scope_rows)
            & quality.in_scope_rows.le(quality.rows)).all()
    t, s, d, m, o, coverage = [read(folder/(sample+"_"+f)) for f in [
        "trades.csv.gz", "summary.csv", "daily.csv.gz", "missed.csv", "orders.csv", "coverage.csv"]]
    keys = ["rule", "scenario"]
    order_key = ["rule", "date", "symbol"]
    assert s.rule.nunique() == 5 and s.scenario.nunique() == 8 and len(s) == 40
    assert set(s.rule) == {"X.65", "X.sec", "N.up", "N.down", "N.break"}
    assert not s.duplicated(keys).any() and not o.duplicated(order_key).any()
    if sample == "later":
        assert refs.group.is_unique and len(quality) == 1
        assert quality.crc_ok.iloc[0] == 6559 and quality.tickers.iloc[0] == 6556
        start, stop, size, partial = "2026-09-01", "2026-12-22", 79, {"2026-11-27"}
        expected = o.date.lt("2026-11-01")
        assert expected.eq(o.quarter.eq("2026q2")).all()
    else:
        assert sample == "summer" and len(quality) == 3
        assert refs.version.tolist() == [7, 7, 17, 17, 34, 34]
        assert refs.part.tolist() == ["directory", "five"]*3
        assert quality.version.tolist() == [7, 17, 34] and quality.crc_ok.tolist() == [6103, 6216, 6300]
        agree(quality.panel_rows, quality.days*quality.tickers)
        start, stop, size, partial = "2026-07-01", "2026-08-31", 43, set()
        full = pd.bdate_range(start, stop).difference([pd.Timestamp("2026-07-03")])
        assert list(coverage.date) == list(full.strftime("%Y-%m-%d"))
        for frame in [o, coverage]:
            expected = np.select([frame.date.le("2026-07-30"), frame.date.le("2026-08-12")], [7, 17], 34)
            assert frame.version.eq(expected).all() and frame.quarter.eq("2026q1").all()
        vintage(root)
    assert coverage.date.is_unique and len(coverage) == size-len(partial)
    assert set(o.date).issubset(coverage.date)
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
        assert len(rows) == x.sessions == size and rows.index.is_unique
        assert rows.index.min() == start and rows.index.max() == stop
        assert set(rows.index)-set(coverage.date) == partial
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
    print(sample, "dates, selection counts and 40 ledger paths verified")


def documents(root, sample):
    ids = ["cik", "accession"]
    folder = root/"test"
    ref = read(HOME/f"release_{sample}_inputs.csv.gz")
    info = read(folder/f"release_{sample}.csv.gz")
    summaries = read(folder/f"release_{sample}_summary.csv")
    assert not ref.duplicated(ids).any()
    endpoint = ("https://www.sec.gov/Archives/edgar/data/"+ref.cik.astype(str)+"/"+
                ref.accession.str.replace("-", "", regex=False)+"/"+ref.accession+"-index.htm")
    assert (ref.url.eq(endpoint) | ref.url.eq(endpoint+"l")).all()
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
        all_trades = read(folder/f"{sample}_trades.csv.gz")
        trades = all_trades[all_trades.rule.str.startswith("N.") & all_trades.scenario.eq("base")]
        first = "2026-08-31" if sample == "later" else "2026-06-30"
        dates = [first]+sorted(read(folder/f"{sample}_daily.csv.gz").date.unique())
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


def check_intervals(values, lo, hi):
    """Rebuild the post-hoc paired-date bands from rolling block sums."""
    data = np.column_stack(values)
    n, cols = data.shape
    step = 20
    k = (n-1)//step
    observed = np.isfinite(data)
    series = np.column_stack([np.nan_to_num(data), observed])
    doubled = np.concatenate([series, series])
    def sums(periods):
        windows = np.lib.stride_tricks.sliding_window_view(doubled, periods, axis=0)
        return windows[:n].sum(axis=-1)
    main = sums(step)
    short = sums(n-k*step)
    rng = np.random.default_rng([20261230, n, step])
    offsets = rng.integers(0, n, (20_000, k+1))
    stats = short[offsets[:, -1]]
    for j in range(k):
        stats += main[offsets[:, j]]
    for j in range(cols):
        if observed[:, j].sum() < 10:
            assert pd.isna(lo[j]) and pd.isna(hi[j])
            continue
        ok = stats[:, j+cols] > 0
        ratio = stats[ok, j]/stats[ok, j+cols]
        agree(np.quantile(ratio, [.025, .975]), [lo[j], hi[j]])


def analogues(root):
    keys = ["date", "rule", "symbol"]
    families = ["N.up", "N.down", "N.break"]
    table = read(root/"test/opening_pairs.csv.gz")
    report = read(root/"test/opening_support.csv")
    assert len(report) == 27 and not report.duplicated(["window", "rule", "match"]).any()
    assert not table.duplicated(keys+["match"]).any()
    assert table.candidates.gt(0).eq(table.peer.notna()).all()
    assert table.peer.ne(table.symbol).all()
    radius = table[["gap_pp", "early_pp", "rv_log2", "liquidity_log2"]].abs()
    radius["gap_pp"] /= 2
    agree(radius.max(axis=1), table.radius)
    assert table.loc[table.match.ne("closest"), "radius"].dropna().le(1+1e-10).all()
    assert table.loc[table.match.eq("near_sector"), "same_sector"].dropna().eq(1).all()
    count = table.pivot(index=keys, columns="match", values="candidates")
    assert count.closest.ge(count.near).all() and count.near.ge(count.near_sector).all()
    for w in ["develop", "validate", "test"]:
        loc = root/("test" if w == "test" else "validate")/w
        master = read(loc/"trades.csv.gz")
        missed = read(loc/"missed.csv.gz")
        ref = pd.concat([master[keys+["pnl", "gross_bp"]], missed[keys]], ignore_index=True)
        ref = ref[ref.rule.isin(families)]
        dates = read(loc/"daily.csv.gz").date
        data, lower, upper = [], [], []
        for label in ["closest", "near", "near_sector"]:
            group = table[table.window.eq(w) & table.match.eq(label)]
            link = group.merge(ref, on=keys, validate="1:1", suffixes=("", "_ref"))
            assert len(link) == len(group) == len(ref)
            assert link.filled.eq(link.pnl_ref.notna()).all()
            agree(link.pnl, link.pnl_ref)
            same = link.event_gross_bp.notna() & link.filled.eq(1)
            agree(link.loc[same, "event_gross_bp"], link.loc[same, "gross_bp"])
            for name in families:
                plans = group[group.rule.eq(name)]
                k = report[report.window.eq(w) & report.rule.eq(name) & report.match.eq(label)].iloc[0]
                tr = plans[plans.filled.eq(1)]
                ok = tr.net_delta_bp.notna()
                good = tr[ok]
                agree([len(plans), plans.peer.count(), len(tr), tr.peer.count(), len(good),
                       good.pnl.sum(), tr[~ok].pnl.sum(), good.same_sector.sum(), good.peer.nunique(),
                       len(good)-len(good.drop_duplicates(["date", "peer"]))],
                      [k.plans, k.with_peer, k.trades, k.pre_match, k.net_pairs, k.paired_usd,
                       k.unpaired_usd, k.same_sector, k.symbols, k.reused])
                for tag in ["gross", "net"]:
                    field = tag+"_delta_bp"
                    agree((plans["event_"+tag+"_bp"]-plans["peer_"+tag+"_bp"]).where(plans.filled.eq(1)),
                          plans[field])
                    day = tr.groupby("date")[field].mean().reindex(dates)
                    agree([day.count(), day.mean()], [k[tag+"_days"], k[field]])
                    data.append(day.to_numpy())
                    lower.append(k[tag+"_lo_bp"])
                    upper.append(k[tag+"_hi_bp"])
                agree(k.event_net_bp-k.peer_net_bp, k.net_delta_bp)
        check_intervals(data, lower, upper)
    print("Three matched control layers and 54 time-block intervals verified")


def cases(root):
    rows = read(root/"test/test/trades.csv.gz")
    t = rows[rows.rule.eq("N.up")].copy()
    daily = t.groupby("date").contribution.sum()
    a = t.nlargest(5, "pnl").event.tolist()
    b = t.nsmallest(5, "pnl").event.tolist()
    days = t.date.isin([daily.idxmax(), daily.idxmin()])
    sample = t[t.event.isin(a+b) | days].set_index("event")
    report = read(root/"test/event_cases.csv").set_index("event")
    raw = read(HOME/"case_documents.csv")
    assert len(sample) == len(report) == 13 and report.index.is_unique
    assert set(sample.index) == set(report.index) == set(raw.event)
    for kind in ["8-K", "EX-99.1"]:
        part = raw[raw.kind.eq(kind)].set_index("event").loc[report.index]
        assert len(part) == len(report)
        assert part.symbol.eq(report.symbol).all() and part["items"].eq(report["items"]).all()
        assert part.time_et.eq(report.time_et).all()
        if kind == "8-K":
            assert part.url.eq(report.url).all()
    for f in raw.itertuples():
        expected = f"https://www.sec.gov/Archives/edgar/data/{f.cik}/{f.event.replace('-', '')}/"
        assert f.url.startswith(expected) and f.bytes > 1_000
    assert raw.sha256.str.fullmatch("[a-f0-9]{64}").all()
    assert raw.url.is_unique and len(raw) == 26
    for key in ["pnl", "qty", "contribution", "gross_bp", "net_bp"]:
        agree(sample.loc[report.index, key], report[key])
    assert report.nsmallest(5, "best").index.tolist() == a
    assert report.nsmallest(5, "worst").index.tolist() == b
    assert report.day.eq("best").eq(report.date.eq(daily.idxmax())).all()
    assert report.day.eq("worst").eq(report.date.eq(daily.idxmin())).all()
    assert report.groupby("date").spy_gross_bp.nunique().eq(1).all()
    agree(report.gross_bp-report.spy_gross_bp, report.gross_less_spy_bp)
    print("Both sides of the announced case sample verified")


def items(root):
    keys = ["cik", "accession"]
    entries = read(HOME/"filing_items.csv.gz")
    assert len(entries) == 1718+217 and not entries.duplicated(keys).any()
    folder = root/"test"
    trades = pd.concat([read(folder/f"release_{k}.csv.gz") for k in ["primary", "later"]])
    linked = trades.merge(entries, on=keys, validate="m:1")
    assert len(linked) == len(trades) == 1718+270
    labels = linked.index_items.fillna("")
    seen = labels.str.contains("2.02", regex=False)
    simple = labels.isin(["2.02", "2.02|9.01"])
    fd = labels.isin(["2.02|7.01", "2.02|7.01|9.01"])
    linked["bucket"] = np.select([simple, fd, ~seen], ["results", "results_fd", "unknown"], default="multiple")
    diffs = read(folder/"item_conflicts.csv")
    assert not diffs.duplicated(keys).any()
    assert not diffs.header_items.eq(diffs.index_items).any()
    assert len(diffs.merge(entries, on=keys+["index_items"])) == len(diffs)
    linked["agreed"] = ~linked.set_index(keys).index.isin(diffs.set_index(keys).index)
    reports = read(folder/"item_groups.csv")
    assert len(reports) == 24 and not reports.duplicated(["window", "rule", "mix"]).any()
    for row in reports.itertuples():
        all_fills = linked[linked.window.eq(row.window) & linked.rule.eq(row.rule)]
        t = all_fills[all_fills.bucket.eq(row.mix)]
        agree([row.trades, row.total, row.share_pct, row.days, row.agree, row.checked, row.net_usd,
               row.contribution_bp, row.wins], [len(t), len(all_fills), 100*len(t)/len(all_fills),
               t.date.nunique(), t.agreed.sum(), t.verified.sum(), t.pnl.sum(),
               1e4*t.contribution.sum(), t.pnl.gt(0).sum()])
    case = read(HOME/"case_documents.csv")
    c = case.merge(entries.rename(columns={"accession": "event"}), on=["cik", "event"], validate="m:1")
    assert len(c) == len(case) and c["items"].eq(c.index_items).all()
    print("SEC item partitions verified for", len(entries), "filings")


def weekday_intervals(table, days, row):
    """Reconstruct rolling multiplicities by start/end differences."""
    n, count = len(days), 20_000
    r = np.random.default_rng([20261231, n, 20])
    start = r.integers(0, n, size=(count, (n+19)//20))
    length = np.full(start.shape[1], 20)
    length[-1] = n-(start.shape[1]-1)*20
    n_firms = table.cik.nunique()
    dates = pd.Index(days).get_indexer(table.date)
    assert (dates >= 0).all()
    x = (table.adjusted_bp*table.weight).to_numpy()/n
    if n_firms:
        issuer = table.cik.rank(method="dense").astype(int).values-1
        prng = np.random.default_rng([20261231, n, n_firms])
    block, joint = [], []
    for sub in np.split(start, 80):
        hits = np.zeros((len(sub), n+21), dtype=np.int32)
        i = np.arange(len(sub))[:, None]
        np.add.at(hits, (i, sub), 1)
        np.add.at(hits, (i, sub+length), -1)
        mult = hits.cumsum(axis=1)
        mult[:, :20] += mult[:, n:n+20]
        assert np.all(mult[:, :n].sum(1) == n)
        selected = mult[:, dates]*x
        block.append(selected.sum(1))
        if n_firms:
            parts = np.zeros((len(sub), n_firms))
            np.add.at(parts, (i, issuer), selected)
            choices = prng.integers(n_firms, size=parts.shape)
            joint.append(parts[i, choices].sum(1))
    agree(np.percentile(np.concatenate(block), [2.5, 97.5]), [row.low_bp, row.high_bp])
    if n_firms:
        agree(np.percentile(np.concatenate(joint), [2.5, 97.5]),
              [row.both_low_bp, row.both_high_bp])
    else:
        assert np.isnan(row.both_low_bp) and np.isnan(row.both_high_bp)


def weekdays(root):
    keys = ["window", "date", "rule", "symbol"]
    expected = {"B.3", "B.12", "B.30", "B.39", "M.QQQ",
                "N.up", "N.down", "N.break", "N.eps", "N.buy"}
    pairs = read(root/"test/weekday_pairs.csv.gz")
    summary = read(root/"test/weekday_summary.csv")
    assert set(pairs.rule) == set(summary.rule) == expected
    assert len(summary) == 30 and not summary.duplicated(["window", "rule"]).any()
    assert pairs.prior_mask.between(0, 15).all()
    assert pairs.prior_mask.map(int.bit_count).eq(pairs.references).all()
    assert (pairs.matched <= (pairs.references.ge(2) & pairs.exact)).all()
    links = read(root/"test/stock_links.csv.gz")
    for w in ["develop", "validate", "test"]:
        loc = root/("validate" if w != "test" else "test")/w
        t = read(loc/"trades.csv.gz")
        t = t[t.rule.isin(expected)]
        p = pairs[pairs.window.eq(w)]
        d = read(loc/"daily.csv.gz")
        u = t.merge(p, on=keys, validate="1:1", suffixes=("_book", ""))
        assert len(u) == len(t) == len(p) and u.weight.between(0, .91).all()
        assert u.exact.eq(u.exit_min.eq(u.exit_plan) & u.entry_min.eq(u.entry_plan)).all()
        for field in ["pnl", "net_bp", "gross_bp"]:
            agree(u[field], u[field+"_book"])
        agree(u.net_bp*u.weight, u.contribution*1e4)
        idmap = links.set_index(keys).cik.reindex(pd.MultiIndex.from_frame(u[keys]))
        agree(u.cik, idmap)
        extra = ["prior_bp", "event_spy_bp", "prior_spy_bp", "timing_bp", "adjusted_bp"]
        assert u[extra].notna().all(axis=1).eq(u.matched).all()
        assert u[extra].isna().all(axis=1).eq(~u.matched).all()
        agree(u.net_bp-u.prior_bp, u.timing_bp)
        agree((u.net_bp-u.event_spy_bp)-(u.prior_bp-u.prior_spy_bp), u.adjusted_bp)
        for row in summary[summary.window.eq(w)].itertuples():
            obs = u[u.rule.eq(row.rule)]
            a, b = obs[obs.matched], obs[~obs.matched]
            assert row.sessions == len(d) and row.days == a.date.nunique()
            assert len(obs) == row.trades and len(a) == row.paired and a.cik.nunique() == row.issuers
            agree([a.pnl.sum(), b.pnl.sum(), a.references.mean()],
                  [row.paired_usd, row.missing_usd, row.avg_prior])
            cols = ["net_bp", "prior_bp", "timing_bp", "adjusted_bp"]
            agree((a[cols].T@a.weight)/len(d), [row.matched_net_bp, row.prior_bp,
                  row.timing_bp, row.adjusted_bp])
            agree(row.common_bp, row.timing_bp-row.adjusted_bp)
            weekday_intervals(a, d.date, row)
    print("All", len(pairs), "same-asset comparisons and 45 sampling bands checked")


def transfers(root):
    dest = root/"test"
    ids = ["source_row", "side", "symbol"]
    info = read(HOME/"index_inputs.csv").query('status=="in_scope"')
    labels = read(HOME/"index_routes.csv")
    e = read(dest/"transfer_evidence.csv")
    assert len(e) == len(info) == len(labels) == 315
    j = info.merge(labels, on=ids, validate="1:1").merge(e, on=ids+["route"], validate="1:1")
    assert len(j) == len(e) and j.flow_date.eq(j.date).all() and j.published.lt(j.date).all()
    assert j.mention.between(1, j.mentions).all()
    assert not j[j.side.eq("drop")].route.eq("not_stated").any()
    keys = [*ids, "window", "date"]
    book = e.set_index(keys)
    gross = read(dest/"rebalance_volume.csv").set_index(keys)
    holdings = read(dest/"manager_inventory.csv").set_index(keys)
    agree(book.o331_bp, gross.reindex(book.index).o331_bp)
    agree(book[["nine_usd", "nine_L"]], holdings.reindex(book.index)[["nine_usd", "nine_L"]])
    assert book.nine_usd.count() == holdings.nine_usd.count()
    spy = e.o331_bp-e.residual_bp
    assert spy.groupby(e.date).std(ddof=0).dropna().lt(1e-6).all()
    t = []
    for w in ["develop", "validate", "test"]:
        loc = root/("validate" if w != "test" else "test")/w
        f = read(loc/"trades.csv.gz")
        t.append(f[f.rule.isin(["P.add", "P.drop"])])
    all_orders = pd.concat(t)
    filled = e[e.pnl.notna()].copy()
    filled["rule"] = "P."+filled.side
    filled["event"] = filled.source_row.astype(str)
    fields = ["symbol", "rule", "event"]
    v = filled.merge(all_orders, on=fields, validate="1:1", suffixes=("", "_order"))
    assert len(filled) == len(v) == len(all_orders) and v.book_date.eq(v.date_order).all()
    assert v.book_window.eq(v.window_order).all()
    agree(v.pnl, v.pnl_order)
    table = read(dest/"transfer_summary.csv")
    assert len(table) == 32 and not table.duplicated(["window", "side", "group"]).any()
    for row in table.itertuples():
        g = e[e.side.eq(row.side)]
        if row.group == "explicit":
            g = g[g.route.isin(["mid400", "small600"])]
        elif row.group != "all":
            g = g[g.route.eq(row.group)]
        a = g if row.window == "all" else g[g.window.eq(row.window)]
        t = g if row.window == "all" else g[g.book_window.eq(row.window)]
        agree([len(a), a.date.nunique(), a.nine_usd.count(), (a.nine_usd < 0.).sum(),
               t.pnl.count(), t.pnl.sum(min_count=1)],
              [row.events, row.dates, row.held, row.opposite, row.fills, row.book_net_usd])
        for field in ["o331_bp", "residual_bp", "nine_L"]:
            x = a[field].dropna().values
            agree([len(x), np.median(x) if len(x) else np.nan, np.mean(x) if len(x) else np.nan],
                  [getattr(row, field+"_"+k) for k in ["n", "median", "mean"]])
    paired = read(dest/"transfer_same_day.csv")
    adds = e[e.side.eq("add")].copy()
    adds["type"] = np.where(adds.route.eq("not_stated"), "unstated", "explicit")
    a = adds.groupby(["date", "type"])
    sizes = a.size().unstack().dropna()
    p = paired.set_index("date").sort_index()
    assert sizes.index.equals(p.index)
    for field, column in [("o331_bp", "stock"), ("residual_bp", "price"), ("nine_L", "fund")]:
        average = a[field].mean().unstack().loc[p.index]
        counts = a[field].count().unstack().loc[p.index]
        for label in ["explicit", "unstated"]:
            agree(sizes[label], p[label+"_n"])
            agree(average[label], p[label+"_"+column])
            agree(counts[label], p[label+"_"+column+"_n"])
        agree(average.explicit-average.unstated, p["gap_"+column])
    print("Transfer routes, holdings, price and account comparisons checked on", len(e), "events")


def seasonal(root):
    a = read(HOME/"venue_inputs.csv")
    b = read(HOME/"season_inputs.csv")
    cols = ["file", "center", "bytes", "rows", "sha256", "url", "month"]
    assert b.file.is_unique and len(b) == 35
    pd.testing.assert_frame_equal(a.loc[a.month.ge("2026-07"), cols].reset_index(drop=True), b[cols])
    assert b.panel_sha256.str.fullmatch("[0-9a-f]{64}").all()
    folder = root/"test"
    x = read(folder/"season_triplets.csv.gz")
    summary = read(folder/"season_comparison.csv")
    key = ["window", "date", "rule", "symbol"]
    t = pd.concat([read(folder/f"{k}_trades.csv.gz").assign(window=k) for k in ["summer", "later"]])
    t = t[t.date.lt("2026-12-01") & t.scenario.eq("base")]
    assert set(x.clock) == {16, 20, 25} and len(x) == len(t)*3
    assert not x.duplicated(key+["clock"]).any()
    paired = x.merge(t[key+["qty", "pnl"]], on=key, how="inner", suffixes=("", "_ref"), validate="m:1")
    assert len(paired) == len(x) and paired.qty.eq(paired.qty_ref).all()
    agree(paired.pnl, paired.original_usd)
    for kind in ["entry_lag", "exit_lag"]:
        assert x[kind].dropna().between(0, 59).all()
    seen = x.entry_lag.notna() & x.exit_lag.notna()
    for estimate in ["first_usd", "last_usd", "stress_usd"]:
        assert x[estimate].notna().eq(seen).all()
    assert x.loc[seen, "first_usd"].gt(x.loc[seen, "stress_usd"]).all()
    assert (x.enough12.le(x.enough60) & x.enough60.le(seen)).all()
    assert x.complete.eq(seen.groupby([x[k] for k in key]).transform("sum").eq(3)).all()
    keys = ["window", "rule", "clock", "subset", "match"]
    assert len(summary) == 5*3*4*2 and not summary.duplicated(keys).any()
    for s in summary.itertuples():
        q = x[x.window.eq(s.window) & x.clock.eq(s.clock) & x.rule.eq(s.rule)]
        if s.subset != "full":
            assert s.window == "summer" and s.subset in ("first_week", "remainder")
            q = q[q.date.between("2026-08-03", "2026-08-07").eq(s.subset == "first_week")]
        sel = {"single_clock": q.first_usd.notna(), "all_clocks": q.complete.eq(1)}[s.match]
        kept = q[sel]
        assert len(q) == s.orders and len(kept) == s.paired
        agree([s.paired_usd, s.excluded_usd, s.original_usd],
              [kept.original_usd.sum(), q[~sel].original_usd.sum(), q.original_usd.sum()])
        agree([s.enough12, s.enough60], [kept.enough12.sum(), kept.enough60.sum()])
        if len(kept):
            agree([s.entry_p50, s.exit_p50], [kept.entry_lag.median(), kept.exit_lag.median()])
        for field in ("first_usd", "last_usd", "stress_usd"):
            agree(getattr(s, field), kept[field].sum(min_count=1))
    print("Three clocks, two periods and August concentration verified", len(t))


def reach(root):
    """Reconcile the news denominator with immutable decisions and monthly counts."""
    home = root/"test"
    t = read(home/"release_reach.csv.gz")
    keys = ["date", "symbol"]
    stages = read(home/"release_stages.csv")
    fields = ["turnover_known", "liquid", "ready", "any_record", "first15", "admitted"]
    flags = ["mapped", "identified", *fields, "relative"]
    assert not t.duplicated(["date", "cik"]).any() and t[flags].isin([0, 1]).all().all()
    assert t.mapped.eq(t.symbol.notna().astype(int)).all()
    for chain in (["mapped", "identified", "turnover_known", "liquid", "ready"],
                  ["identified", "any_record", "first15", "admitted", "relative"],
                  ["liquid", "admitted"]):
        assert (np.diff(t[chain].values, axis=1) <= 0).all()
    assert t.kind.eq("unused").equals(t.identified.eq(0))
    assert t.later_kind.eq("unused").equals(t.identified.eq(0))
    assert t.cap_rank.isin([-1, *range(1, 11)]).all()
    assert not t[t.identified.eq(1)].duplicated(keys).any()
    t["overnight"] = 1
    t["year"] = t.date.str[:4].astype(int)
    t["month"] = t.date.str[:7]
    audit = read(home/"audit/event_counts.csv")
    audit = audit[audit.kind.eq("results")].set_index("month")
    for col, field in [("identified", "mapped"), ("admitted", "liquid_and_rich")]:
        agree(t.groupby("month")[col].sum().loc[audit.index], audit[field])
    counts = read(home/"rerank_months.csv.gz")
    ranked = counts[counts.month.ge("2015-01") & counts.pool.eq("original")]
    requested = []
    for period in ("develop", "validate", "test"):
        folder = root/("test" if period == "test" else "validate")/period
        for file in ("trades", "missed"):
            part = read(folder/(file+".csv.gz"))
            requested.append(part[[*keys, "rule"]].assign(window=period))
    orders = pd.concat(requested, ignore_index=True)
    for mode in ("up", "down", "break"):
        rule = "N."+mode
        n = mode+"_rank"
        assert t[n].ge(0).all() and (t.loc[t[n].gt(0), "relative"] == 1).all()
        if mode != "break":
            assert t.loc[t[n].gt(0), "ready"].eq(1).all()
        ranked_days = t[t[n].gt(0)].sort_values(["date", n])
        agree(ranked_days[n], ranked_days.groupby("date").cumcount()+1)
        t[mode] = t[n].gt(0).astype(int)
        t[mode+"_order"] = t[n].between(1, 3).astype(int)
        selected = t[t[mode+"_order"].eq(1)]
        observed = orders[orders.rule.eq(rule)]
        assert len(observed) == len(selected) == len(observed.merge(
            selected, on=["window", *keys], validate="1:1"))
        group = ranked[ranked.rule.eq(rule)].set_index("month")
        for field, column in [(mode, "candidates"), (mode+"_order", "orders")]:
            agree(t.groupby("month")[field].sum().loc[group.index], group[column])
    ids = ["window", "year"]
    expected = stages.set_index(ids)
    compiled = t.groupby(ids)[list(expected.columns)].sum()
    assert set(compiled.index) == set(expected.index) and expected.index.is_unique
    agree(compiled.loc[expected.index], expected)
    results = read(home/"release_attrition.csv")
    assert len(results) == 36 and not results.duplicated(["window", "sample", "field"]).any()
    for (period, sample), block in results.groupby(["window", "sample"]):
        assert set(block.field) == set(fields) and sample in ("identified", "ready")
        block = block.set_index("field").loc[fields]
        group = t[t.window.eq(period) & t.kind.eq("stock")]
        if sample == "ready":
            group = group[group.ready.eq(1)]
        joint = ["month", "cap_rank"]
        a = group[group.later_kind.ne("stock")]
        b = group[group.later_kind.eq("stock")]
        weights = a[a.cap_rank.gt(0)].groupby(joint).size()
        controls = b.groupby(joint).size()
        valid = weights.loc[weights.index.intersection(controls.index)]
        assert block.cells.eq(len(valid)).all()
        for key, x in [("missing", a), ("retained", b)]:
            assert block[key].eq(len(x)).all()
            agree(block[key+"_observed"], x[fields].sum())
            agree(block[key+"_pct"], x[fields].mean()*100)
            cells = x.set_index(joint)
            keep = cells[cells.index.isin(valid.index)]
            assert block[key+"_matched"].eq(len(keep)).all()
            if not len(valid):
                assert block[key+"_matched_pct"].isna().all()
                continue
            scale = valid/keep.groupby(level=[0, 1]).size()
            w = scale.reindex(keep.index).to_numpy()
            agree(block[key+"_matched_pct"], (w @ keep[fields].values)/w.sum()*100)
    print("Release denominator and later classifications verified", len(t))


def verify(root):
    if not __debug__:
        raise RuntimeError("Run without -O")
    historical(root)
    recent(root)
    recent(root, "summer")
    analogues(root)
    weekdays(root)
    transfers(root)
    cases(root)
    items(root)
    reach(root)
    for sample in ["primary", "later", "summer"]:
        documents(root, sample)
    tape(root)
    seasonal(root)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
