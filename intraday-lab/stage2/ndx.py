"""Annual Nasdaq-100 transfer checks, registered in PLAN §25.

Only two rules. All additions share one calendar event each year, as do
all deletions. No assumption of an execution at the closing auction.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from inputs import CACHE
from account import settle
from bars import calendar
from earlier import Order
from earlier_io import directory
from ledger import CAL as PRIMARY, Observation, PrintPair, replay_days
import ndx_io
from ndx_notices import CAL, YEARS, releases
from panels import read_panel
from scoring import OUT, publish

WINDOWS = dict(earlier=(2012, 2014), develop=(2015, 2019), validate=(2020, 2022),
               test=(2023, 2025), continuous=(2012, 2025), recent=(2026, 2026))
CASES = ["base", "free", "stress", "late", "stress_late", "partial", "stock15", "10k"]
CLOCKS = {"add": "flow", "drop": "effective"}
DAYS = CAL.dates
FULL = DAYS[CAL.full]


def clocks(clock, five):
    """Last decision bar, number of observed minutes, entry minute."""
    if clock == "add":
        return 329, 330, 335 if five else 331
    assert clock == "drop"
    return (4, 5, 10) if five else (3, 4, 5)


def prior_liquidity(raw, names, date, minimum):
    """Lag by actual full sessions, retaining absent days in the denominator."""
    prior = FULL[FULL < date][-20:]
    assert len(prior) == 20 and raw.index.is_unique
    selected = raw.reindex(pd.MultiIndex.from_product([prior, names], names=["date", "symbol"]))
    value = selected.dollars.where(selected.bars.ge(minimum))
    totals = value.groupby(level="symbol").agg(["count", "median"])
    return totals["count"], totals["median"].where(totals["count"].ge(16))


def history(year, names, frame):
    if year == 2026:
        return frame.set_index(["date", "symbol"])[["bars", "dollars"]]
    groups = []
    for m in (10, 11, 12):
        month = f"{year}-{m:02}"
        fields = ["symbol", "day", "minutes", "dollars"]
        tape = pd.read_parquet(directory(month)/f"{month}-daily.parquet", columns=fields,
                               filters=[("symbol", "in", names)])
        tape["date"] = calendar(month).dates[tape.pop("day")]
        groups.append(tape)
    daily = pd.concat(groups, ignore_index=True).rename(columns={"minutes": "bars"})
    return daily.set_index(["date", "symbol"], verify_integrity=True)


def schedule(roster, days, quotes, date, clock, five):
    """Rank without inspecting either entry or exit execution observations."""
    symbols = roster.symbol.tolist()
    assert len(symbols) == len(set(symbols))
    last, decide, entry = clocks(clock, five)
    key = f"c{last}"
    caps = f"cap{decide}"
    z = roster[["year", "symbol", "side"]].reset_index(drop=True).copy()
    z["date"], z["clock"] = date, clock
    seen, typical = prior_liquidity(days, symbols, date, 60 if five else 300)
    z["days_seen"] = z.symbol.map(seen)
    z["liquidity"] = z.symbol.map(typical)
    z["price"] = z.symbol.map(quotes[key])
    z["capacity"] = z.symbol.map(quotes[caps])
    z["full"] = int(date in FULL)
    z["observed"] = z.price.notna().astype(int)
    z["price_ok"] = z.price.ge(10).astype(int)
    z["room"] = z.capacity.ge(1).astype(int)
    eligible = (z.full.eq(1) & z.price_ok.eq(1) & z.room.eq(1) & z.liquidity.ge(20e6))
    z["eligible"] = eligible.astype(int)
    candidates = z[eligible & z.side.eq(clock)].sort_values(["liquidity", "symbol"], ascending=[False, True])
    z["rank"] = 0
    z.loc[candidates.index, "rank"] = np.arange(1, len(candidates)+1)
    z["selected"] = z["rank"].between(1, 3).astype(int)
    z["decide"], z["entry"] = decide, entry
    return z


def priced(z, quotes, five):
    date = z.date.iloc[0]
    out = []
    # Gross contrast includes both directions without using the account ranking.
    entry = int(z.entry.iloc[0])
    x = quotes.x385.where(quotes.t385.eq(385))/quotes[f"o{entry}"]-1
    z["gross_bp"] = z.symbol.map(x*1e4)
    for r in z[z.selected.eq(1)].sort_values("rank").itertuples():
        p = Order(DAYS.get_loc(date), r.symbol, r.decide, r.entry, 385, r.price, int(r.capacity),
                  r.liquidity, "stock", str(r.year), r.liquidity)
        t = quotes.loc[r.symbol]

        def order(delay):
            buy, sell = r.entry+4*delay, 385+2*delay
            return PrintPair(t[f"o{buy}"], t[f"v{buy}"], t[f"x{sell}"], t[f"v{sell}"], int(t[f"t{sell}"]))

        base = order(0)
        out.append(Observation(p, base, base if five else order(1)))
    return out


def match_reference(expected, actual):
    """Match selections, decision price, volume cap and both execution clocks."""
    source = {(PRIMARY.dates[x.plan.day], x.plan.symbol): x for x in expected
              if PRIMARY.dates[x.plan.day].month == 12}
    found = {(DAYS[x.plan.day], x.plan.symbol): x for x in actual}
    assert set(source) == set(found) and len(actual) == len(found)

    def inputs(x):
        p = x.plan
        return [p.decide, p.entry, p.exit, p.reference, p.cap, p.score, p.liquidity,
                *[v for pair in [x.base, x.late] for v in
                  [pair.buy, pair.buy_volume, pair.sell, pair.sell_volume, pair.sold]]]

    for key in source:
        np.testing.assert_allclose(inputs(source[key]), inputs(found[key]), rtol=2e-13, atol=1e-10, equal_nan=True)
    return len(source)


def build():
    records = releases()
    control = ndx_io.sp_reference()
    main = read_panel(CACHE/"runs/test/primary.parquet")
    checks = {}
    snapshots = []
    observations = {k: [] for k in CLOCKS}
    comparison = {k: [] for k in CLOCKS}
    market = {}
    for year in YEARS:
        five = year == 2026
        targets = records[records.year.eq(year)].copy()
        other = control[control.year.eq(year)]
        names = sorted(set(other.symbol) | set(targets.symbol))
        frame = pd.read_parquet(ndx_io.path(year))
        days = history(year, names, frame)

        def quotes(day):
            return frame[frame.date.eq(day)].set_index("symbol", verify_integrity=True)

        for (clock, date), g in other.groupby(["side", "date"]):
            q = quotes(date)
            choices = schedule(g, days, q, date, clock, False)
            comparison[clock].extend(priced(choices, q, False))
        if not five:
            month = f"{year}-12"
            trading_days = calendar(month).dates
            tape = pd.read_parquet(directory(month)/f"{month}-funds.parquet", filters=[("symbol", "=", "QQQ")])
            for t in tape.itertuples():
                market[trading_days[t.day], t.minute] = t.open
        for clock, key in CLOCKS.items():
            date = targets[key].iloc[0]
            q = quotes(date)
            choices = schedule(targets, days, q, date, clock, five)
            observations[clock].extend(priced(choices, q, five))
            snapshots.append(choices.drop(columns=["price", "capacity"]))
    for clock in CLOCKS:
        checks[clock] = match_reference(main["P."+clock], comparison[clock])
    print("Matched S&P December controls", checks, flush=True)
    return observations, pd.concat(snapshots, ignore_index=True), market


def cohorts(z):
    rows = []
    for (date, clock), g in z.groupby(["date", "clock"]):
        item = dict(date=date, year=date.year, clock=clock, full=g.full.iloc[0])
        for side in CLOCKS:
            x = g[g.side.eq(side)]
            item[side+"_n"], item[side+"_seen"] = len(x), x.gross_bp.count()
            item[side+"_bp"] = x.gross_bp.mean()
        other = "add" if clock == "drop" else "drop"
        item["difference_bp"] = item[clock+"_bp"]-item[other+"_bp"]
        rows.append(item)
    return pd.DataFrame(rows)


def orders(ledger, market):
    t = ledger.trades.copy()
    t["qqq_bp"] = [1e4*(market.get((r.date, r.exit_min), np.nan)/
                        market.get((r.date, r.entry_min), np.nan)-1) for r in t.itertuples()]
    t["over_qqq_bp"] = t.net_bp-t.qqq_bp
    t["reason"] = "filled"
    keep = "date symbol entry_min exit_min requested qty outage notional gross commission regulatory spread slip outage_cost pnl gross_bp net_bp buy_pct sell_pct qqq_bp over_qqq_bp reason".split()
    if len(ledger.missed):
        t = pd.concat([t, ledger.missed], ignore_index=True)
    return t[keep].sort_values(["date", "symbol"]).reset_index(drop=True)


def measure(ledger, events, trades):
    dates = pd.DatetimeIndex(events.date, name="date")
    d = ledger.daily
    assert d[~d.index.isin(dates)].orders.eq(0).all()
    dateset = d.loc[dates].copy()
    dateset["spread_pair_bp"] = events.set_index("date").difference_bp
    t = trades[trades.reason.eq("filled")]
    net = 100*((1+d.ret).prod()-1)
    cash = d.nav.iloc[0]
    np.testing.assert_allclose(t.pnl.sum(), cash*net/100, atol=1e-7)
    a = events.difference_bp.dropna()
    strip = (1+d.ret).prod()/(1+d.ret.max())-1
    row = dict(batches=len(dates), full=events.full.sum(), active=dateset.fills.gt(0).sum(), plans=d.orders.sum(),
               orders=len(t), matched=t.qqq_bp.count(), mean_over_qqq_bp=t.over_qqq_bp.mean(),
               positive_dates=d.pnl.gt(1e-8).sum(), net_usd=t.pnl.sum(),
               gross_usd=t.gross.sum(), costs_usd=t.gross.sum()-t.pnl.sum(), net_pct=net,
               ex_best_pct=100*strip, paired_dates=len(a), spread_bp=a.mean(), median_spread_bp=a.median(),
               positive_spreads=a.gt(0).sum(), spread_ex_best_bp=a.drop(a.nlargest(1).index).mean())
    return dateset.reset_index(), row


def accounts(obs, events, market):
    summaries, days, fills = [], [], []
    due = DAYS.searchsorted([settle(d) for d in DAYS])
    for name, (start, end) in WINDOWS.items():
        dates = np.flatnonzero((DAYS.year >= start) & (DAYS.year <= end))
        for clock, plans in obs.items():
            subset = events[events.year.between(start, end) & events.clock.eq(clock)]
            for case in (CASES if name != "recent" else ["base", "stress", "stock15"]):
                book = replay_days(plans, 3, case, DAYS, dates, due, uniform_tier="stock")
                trade = orders(book, market)
                daily, out = measure(book, subset, trade)
                labels = dict(clock=clock, window=name, scenario=case)
                summaries.append(dict(**labels, **out))
                days.append(daily.assign(**labels))
                fills.append(trade.assign(**labels))
    return dict(summary=pd.DataFrame(summaries), dates=pd.concat(days, ignore_index=True),
                orders=pd.concat(fills, ignore_index=True))


def run(root=OUT, check=False):
    ndx_io.run()
    obs, candidates, market = build()
    if check:
        return
    events = cohorts(candidates)
    results = accounts(obs, events, market)
    for key, t in dict(roster=candidates, cohorts=events, **results).items():
        suffix = ".csv.gz" if key in ("dates", "orders") else ".csv"
        publish(t, root/"test"/("ndx_"+key+suffix), precision="%.14g")
    print("Priced", len(events), "annual batches by trading clock and", len(candidates)//2, "security changes")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    cli.add_argument("--check", action="store_true")
    run(**vars(cli.parse_args()))
