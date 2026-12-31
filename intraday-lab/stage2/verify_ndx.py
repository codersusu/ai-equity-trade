"""Independent, offline annual cohort and cash checks. No trading code imports."""
import argparse
import hashlib
from math import ceil
from pathlib import Path

import numpy as np
import pandas as pd

HOME = Path(__file__).resolve().parent
SPLITS = dict(earlier=(2012, 2014), develop=(2015, 2019), validate=(2020, 2022),
              test=(2023, 2025), continuous=(2012, 2025), recent=(2026, 2026))


def read(path):
    return pd.read_csv(path, keep_default_na=False, na_values=[""], float_precision="round_trip")


def agree(x, y):
    np.testing.assert_allclose(x, y, atol=1e-6, rtol=2e-8, equal_nan=True)


def check_sources():
    notices = read(HOME/"ndx_notices.csv").set_index("year", verify_integrity=True)
    inputs = read(HOME/"ndx_inputs.csv")
    assert set(inputs.year) == set(notices.index) == set(range(2012, 2027))
    assert inputs.groupby("year").panel_sha256.nunique().eq(1).all()
    assert inputs.groupby("year").roster_sha256.nunique().eq(1).all()
    table = pd.concat([read(HOME/name) for name in ("earlier_minutes.csv", "hf_inputs.csv")])
    refs = table.set_index("file")
    for year, row in notices.iterrows():
        event, release, prior = [pd.Timestamp(row[col]) for col in ["effective", "published", "flow"]]
        assert event.year == year and event.month == 12 and event.dayofweek == 0
        assert prior.dayofweek == 4 and (event-prior).days == 3 and release < prior
        assert 15 <= prior.day <= 21
        adds, drops = set(row["add"].split("|")), set(row["drop"].split("|"))
        assert not adds & drops and adds and drops
        q = inputs[inputs.year.eq(year)]
        if year < 2026:
            assert len(q) == 1
            r = q.iloc[0]
            assert r.source == f"finn-{year}-12.parquet"
            for c in ("sha256", "bytes", "url"):
                assert r[c] == refs.at[r.source, c]
            assert r.requested >= len(adds)+len(drops)+2
            assert r.shared_daily > 0 and r.shared_open >= r.shared_late > 0
        else:
            t = q[q.source.eq("directory")].iloc[0]
            manifest = read(HOME/"later_inputs.csv").set_index("group")
            for c in ("sha256", "bytes", "offset", "url"):
                assert t[c] == manifest.at["directory", c]
            assert t.requested == len(adds | drops) and t.found == len(q)-1
            names = [name.split("/")[-1].removesuffix(".csv") for name in q.source if name != "directory"]
            assert set(names).issubset(adds | drops) and len(set(names)) == t.found
            assert t.roster_sha256 == hashlib.sha256("|".join(sorted(adds | drops)).encode()).hexdigest()
    return notices


def classify(notices, roster, compare):
    assert not roster.duplicated(["year", "clock", "symbol"]).any()
    assert len(compare) == 30
    panel = compare.set_index(["year", "clock"], verify_integrity=True)
    for (year, clock), group in roster.groupby(["year", "clock"]):
        row = panel.loc[year, clock]
        day = notices.at[year, "flow" if clock == "add" else "effective"]
        full = int(day not in ("2012-12-24", "2018-12-24"))
        assert row.date == day and group.date.eq(day).all()
        assert row.full == full and group.full.eq(full).all()
        assert group.entry.eq((335 if clock == "add" else 10) if year == 2026 else
                              (331 if clock == "add" else 5)).all()
        ok = (group.days_seen.ge(16) & group.full.eq(1) & group.price_ok.eq(1) & group.observed.eq(1) &
              group.room.eq(1) & group.liquidity.ge(20e6))
        assert group.liquidity.isna().equals(group.days_seen.lt(16))
        assert group.eligible.eq(1).equals(ok)
        ranking = group[ok & group.side.eq(clock)].sort_values(["liquidity", "symbol"], ascending=[False, True])
        assert ranking["rank"].tolist() == list(range(1, len(ranking)+1))
        assert group.loc[~group.index.isin(ranking.index), "rank"].eq(0).all()
        assert set(group[group.selected.eq(1)].symbol) == set(ranking.symbol.iloc[:3])
        for side in ("add", "drop"):
            subset = group[group.side.eq(side)]
            assert set(subset.symbol) == set(notices.at[year, side].split("|"))
            assert len(subset) == row[side+"_n"]
            assert subset.gross_bp.count() == row[side+"_seen"]
            agree(subset.gross_bp.mean(), row[side+"_bp"])
        agree(row.difference_bp, (1 if clock == "add" else -1)*(row.add_bp-row.drop_bp))
        if not full:
            assert group.gross_bp.isna().all()


def charge(x):
    return ceil(x*100-1e-9)/100


def costs(r):
    """Reconstruct leg amounts from notional and the raw gain."""
    q = int(r.qty)
    bid, sale = r.notional, r.notional+r.gross
    assert 0 < q <= r.requested and bid > 0 and sale > 0
    side = {"free": (0, 0), "stress": (4, 6), "stress_late": (4, 6), "stock15": (6, 9)}
    half, slide = side.get(r.scenario, (2, 2))
    p = int(r.scenario == "partial" and r.sell_pct > 1)
    if r.scenario == "partial":
        assert r.buy_pct <= 1+1e-8
    elif r.qty != r.requested:
        raise AssertionError("Unexpected partial fill")
    buy = bid*(1+(half+slide)*1e-4)
    sell = sale*(1-(half+slide+10*p+50*r.outage)*1e-4)
    commission = reg = 0.
    if r.scenario != "free":
        commission = sum(charge(min(.01*amt, max(1., q/200))) for amt in (buy, sell))
        reg = 2*charge(q*3e-6)+charge(sell*20.6e-6)+charge(min(q*.000195, 9.79))
    agree([r.spread, r.slip, r.commission, r.regulatory, r.outage_cost, r.pnl],
          [(bid+sale)*half*1e-4, (bid+sale)*slide*1e-4+sale*p*.001,
           commission, reg, sale*.005*r.outage, sell-buy-reg-commission])
    agree([r.gross_bp, r.net_bp], [r.gross*10000/bid, r.pnl*10000/bid])
    if hasattr(r, "over_qqq_bp"):
        agree(r.over_qqq_bp, r.net_bp-r.qqq_bp)


def attribution(folder, roster, cohort):
    a = read(folder/"ndx_prior.csv")
    paired = read(folder/"ndx_paired.csv").set_index("year", verify_integrity=True)
    k = ["date", "symbol", "side", "eligible"]
    db = roster[roster.clock.eq("drop")].set_index(k, verify_integrity=True).sort_index()
    seen = a.set_index(k, verify_integrity=True).sort_index()
    pd.testing.assert_index_equal(seen.index, db.index)
    agree(seen.gross_bp, db.gross_bp)
    base = cohort[cohort.clock.eq("drop")].set_index("year", verify_integrity=True)
    assert len(paired) == 15
    agree(paired.security_bp, base.difference_bp)
    doubles = {2015: {"LILA", "LILAK"}, 2017: {"DISCA", "DISCK"},
               2020: {"LBTYA", "LBTYK"}, 2021: {"FOXA", "FOX"}}

    def diff(t, key="gross_bp"):
        both = t.groupby("side")[key].mean().reindex(["drop", "add"])
        return both.iloc[0]-both.iloc[1]

    for day, obs in a.groupby("date"):
        year = int(day[:4])
        r = paired.loc[year]
        assert day == r.date
        assert set(obs.loc[obs.issuer.duplicated(keep=False), "symbol"]) == doubles.get(year, set())
        common = obs.dropna(subset=["gross_bp", "prior7_bp", "prior14_bp"])
        assert r.common_add == common.side.eq("add").sum() and r.common_drop == common.side.eq("drop").sum()
        if not base.at[year, "full"]:
            assert r.state == "short" and common.empty
        elif common.side.nunique() == 2:
            assert r.state == "comparable"
        else:
            assert r.state in ("prior_not_full", "not_two_sides")
        d7, d14 = diff(common, "prior7_bp"), diff(common, "prior14_bp")
        active = diff(common)
        firms = obs.groupby(["issuer", "side"], as_index=False).gross_bp.mean().dropna()
        contrasts = pd.Series([diff(firms.drop(i)) for i in firms.index], dtype=float).dropna()
        median = obs.groupby("side").gross_bp.median().reindex(["drop", "add"]).to_numpy()
        assert r.leave_one_n == len(contrasts)
        agree([r.median_gap_bp, r.issuer_bp, r.leave_one_min_bp, r.eligible_bp, r.common_bp,
               r.prior7_bp, r.prior14_bp, r.net7_bp, r.net14_bp],
              [median[0]-median[1], diff(firms), contrasts.min(), diff(obs[obs.eligible.eq(1)]),
               active, d7, d14, active-d7, active-d14])
        if obs.gross_bp.isna().any() and np.isfinite(r.security_bp):
            hypothetical = obs.copy()
            sign = hypothetical.side.map({"add": 1, "drop": -1})
            hypothetical["gross_bp"] = hypothetical.gross_bp.fillna(sign*r.missing_tilt_bp)
            assert hypothetical.gross_bp.notna().all()
            agree(diff(hypothetical), 0.)
        else:
            assert np.isnan(r.missing_tilt_bp)


def baskets(folder, roster):
    d = read(folder/"ndx_baskets.csv")
    t = read(folder/"ndx_basket_orders.csv.gz")
    stats = read(folder/"ndx_basket_summary.csv")
    k = ["date", "basket", "scenario"]
    assert not d.duplicated(k).any() and not t.duplicated(k+["symbol"]).any()
    assert len(d) == 3*(14*4+3) and len(stats) == 3*7
    assert set(d.basket) == {"top_drop", "all_add", "all_drop"}
    assert set(d.scenario) == {"base", "stress", "stock15", "partial"}
    db = roster[roster.clock.eq("drop")]
    assert set(db.date) == set(d.date)
    assert len(t) == d.plans.sum() and t.reason.eq("filled").equals(t.qty.gt(0))
    for r in d.itertuples():
        q = db[db.date.eq(r.date)]
        if r.basket == "top_drop":
            eligible = q[q.selected.eq(1)]
            assert r.seats == 3
        else:
            side = r.basket.split("_")[1]
            eligible = q[q.side.eq(side) & q.eligible.eq(1)]
            assert r.seats == max(1, len(eligible))
        ids = eligible.set_index("symbol")
        book = t[t.date.eq(r.date) & t.basket.eq(r.basket) & t.scenario.eq(r.scenario)]
        assert set(ids.index) == set(book.symbol) and r.plans == len(ids)
        assert r.full == q.full.iat[0] and r.filled == book.qty.gt(0).sum() and r.outages == book.outage.sum()
        for order in book[book.qty.gt(0)].itertuples():
            assert order.entry_min == ids.at[order.symbol, "entry"] < 385 <= order.exit_min <= 390
            costs(order)
            if order.exit_min == 385:
                agree(order.gross_bp, ids.at[order.symbol, "gross_bp"])
        agree([r.gross_usd, r.costs_usd, r.net_usd, r.net_bp],
              [book.gross.sum(), book.fees.sum(), book.pnl.sum(), book.pnl.sum()/3])
        agree(book.fees, book.gross-book.pnl)
    assert not stats.duplicated(["period", "basket", "scenario"]).any()
    for r in stats.itertuples():
        x = d[d.basket.eq(r.basket) & d.scenario.eq(r.scenario)]
        x = x[x.date.str.startswith("2026-").eq(r.period == "2026")]
        full = x[x.full.eq(1)]
        assert r.batches == len(x) and len(full) == r.comparable and r.active == full.filled.gt(0).sum()
        assert r.plans == full.plans.sum() and r.orders == full.filled.sum() and r.outages == full.outages.sum()
        net = full.net_usd.sort_values()/3
        assert r.positive == net.gt(0).sum()
        agree([r.mean_gross_bp, r.mean_cost_bp, r.mean_bp, r.median_bp, r.ex_best_bp],
              [full.gross_usd.mean()/3, full.costs_usd.mean()/3, net.mean(), net.median(), net.iloc[:-1].mean()])
    print("Checked", len(d), "fixed cash baskets,", len(t), "plans and 15 paired Mondays")


def run(root=HOME/"results"):
    notices = check_sources()
    folder = root/"test"
    roster = read(folder/"ndx_roster.csv")
    cohort = read(folder/"ndx_cohorts.csv")
    dates = read(folder/"ndx_dates.csv.gz")
    orders = read(folder/"ndx_orders.csv.gz")
    summary = read(folder/"ndx_summary.csv")
    classify(notices, roster, cohort)
    keys = ["clock", "window", "scenario"]
    assert len(summary) == (5*8+3)*2 and not summary.duplicated(keys).any()
    assert set(summary.window) == set(SPLITS)
    assert not dates.duplicated(keys+["date"]).any() and not orders.duplicated(keys+["date", "symbol"]).any()
    statuses = set(orders.reason)
    assert statuses <= {"filled", "size", "missing_entry", "budget", "thin"}
    assert dates.orders.sum() == len(orders)
    all_dates = dict(tuple(dates.groupby(keys)))
    all_orders = dict(tuple(orders.groupby(keys)))
    assert set(all_dates) == set(map(tuple, summary[keys].to_numpy()))
    assert set(all_orders).issubset(set(all_dates))
    for t in summary.itertuples():
        lo, hi = SPLITS[t.window]
        group = (t.clock, t.window, t.scenario)
        d = all_dates[group].sort_values("date")
        a = all_orders.get(group, orders.iloc[:0])
        b = a[a.reason.eq("filled")]
        chosen = roster[roster.year.between(lo, hi) & roster.clock.eq(t.clock) & roster.selected.eq(1)]
        assert set(zip(chosen.date, chosen.symbol)) == set(zip(a.date, a.symbol))
        events = cohort[cohort.year.between(lo, hi) & cohort.clock.eq(t.clock)].sort_values("date")
        assert d.date.tolist() == events.date.tolist() and t.batches == len(d) == hi-lo+1
        agree(d.spread_pair_bp, events.difference_bp)
        assert t.active == d.fills.gt(0).sum() and t.full == events.full.sum()
        assert t.plans == len(a) and t.orders == len(b) and t.positive_dates == d.pnl.gt(1e-8).sum()
        assert t.matched == b.qqq_bp.count()
        agree(t.mean_over_qqq_bp, b.over_qqq_bp.mean())
        for row in b.itertuples():
            sel = chosen[chosen.symbol.eq(row.symbol) & chosen.date.eq(row.date)].iloc[0]
            late = row.scenario in ("late", "stress_late")
            assert sel.entry+4*late == row.entry_min < 385+2*late <= row.exit_min <= 390
            if row.exit_min == 385:
                agree(row.gross_bp, sel.gross_bp)
            costs(row)
        level = start = 10_000 if t.scenario == "10k" else 30_000
        changes = []
        for r in d.itertuples():
            trades = b[b.date.eq(r.date)]
            assert r.orders == a.date.eq(r.date).sum() and r.fills == len(trades) <= 3
            net = trades.pnl.sum()
            agree([r.nav, r.settled, r.pnl, r.ret, r.exposure],
                  [level, level, net, net/level, trades.notional.sum()/level])
            changes.append(net/level)
            level += net
        factors = 1+np.array(changes)
        agree([t.net_usd, t.gross_usd, t.costs_usd, t.net_pct, t.ex_best_pct],
              [level-start, b.gross.sum(), b.gross.sum()-b.pnl.sum(), 100*(level/start-1),
               100*(factors.prod()/max(1., factors.max())-1)])
        gap = events.difference_bp.dropna().sort_values()
        assert t.paired_dates == len(gap) and t.positive_spreads == gap.gt(0).sum()
        agree([t.spread_bp, t.median_spread_bp, t.spread_ex_best_bp],
              [gap.mean(), gap.median(), gap.iloc[:-1].mean()])
    print("Verified", len(roster)//2, "announced changes,", len(dates), "dated observations and",
          len(summary), "annual adjustment paths")
    attribution(folder, roster, cohort)
    baskets(folder, roster)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    run(cli.parse_args().out)
