"""Short post-primary check on an independent bar source and later dates.

No ticker, rule, clock or test here changes formal admission. The available
5-minute labels force a later entry than the main one-minute study.
"""
import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

import insiders
from issuers import (Identity, old_pool, ownership_availability,
                     statement_availability)
import fundamentals
from later_io import CAL, DEST, prepare
from ledger import PrintPair, costs, settle
from pools import FUNDS
from release_check import headers
from scoring import OUT, publish
from stock_rules import choose

RULES = ["N.up", "N.down", "N.break", "X.65", "X.sec"]
SCENARIOS = ["base", "free", "stress", "stock15", "late", "stress_late", "10k", "outage5"]
START, SWITCH = "2026-09-01", "2026-11-01"
DAYS = CAL.dates
OBS = np.flatnonzero(DAYS >= START)
STAGE = np.flatnonzero((DAYS >= START) & CAL.full)
PRIORS = [("2025q3", False), ("2025q4", False), ("2026q1", False), ("2026q2", True)]
OLD = set(old_pool())


def book(quarter):
    """Lag the availability of the two new SEC bulk snapshots."""
    if quarter not in ("2026q1", "2026q2", "2026q3"):
        raise ValueError(quarter)
    blocks = PRIORS+([("2026q3", True)] if quarter == "2026q3" else [])
    if quarter == "2026q1":
        blocks = [("2025q2", False)]+PRIORS[:-1]
    link, report = [], []
    for q, extra in blocks:
        folder = DEST if extra else insiders.DEST
        x = pd.read_csv(folder/f"{q}-links.csv.gz", keep_default_na=False, parse_dates=["date"])
        link.append(ownership_availability(x) if not extra else x)
        folder = DEST if extra else fundamentals.DEST
        y = pd.read_csv(folder/f"{q}-data.csv.gz", keep_default_na=False, dtype={"filed": str})
        report.append(statement_availability(y))
    data = pd.concat(report, ignore_index=True)
    data["sic"] = pd.to_numeric(data.sic, errors="coerce")
    # Identity requires observations strictly before the query. Also ensure
    # no later calendar records creep into the delayed quarterly snapshots.
    cutoff = pd.Period(quarter.upper(), freq="Q").end_time
    seen = pd.concat(link, ignore_index=True)
    assert data.accession.is_unique
    return Identity(seen.loc[seen.date <= cutoff], data.loc[data.date <= cutoff])


def overnight(data, cal=CAL, first=STAGE[0]):
    assert first > 0
    cut = cal.dates+pd.Timedelta(hours=9, minutes=15)
    start = cal.dates[first-1]+pd.Timedelta(hours=16)
    records = data[data.reported_et.between(start, cut[-1])].copy()
    i = cut.searchsorted(records.reported_et)
    assert (i > 0).all()
    recorded = records.reported_et.ge(cal.dates[i-1]+pd.Timedelta(hours=16))
    records["i"] = i
    return records[recorded & cal.full[i] & cal.full[i-1]].copy()


def features(panel, cal=CAL, stage=STAGE):
    """All history uses the full grid of days, including missing vendor rows."""
    assert not panel.duplicated(["symbol", "day"]).any()
    assert len(panel) == panel.symbol.nunique()*int(cal.full.sum())
    hist = panel.loc[~panel.symbol.isin(FUNDS)].copy()
    assert hist.groupby("symbol", sort=False).day.apply(lambda x: x.is_monotonic_increasing).all()
    hist.loc[hist.bars < 60, "dollars"] = np.nan
    old = hist.groupby("symbol", sort=False)[["dollars", "dv15", "close"]].shift(1)
    for k, field in [("dollars", "liquidity"), ("dv15", "median15")]:
        hist[field] = old[k].groupby(hist.symbol, sort=False).rolling(20, min_periods=16).median().droplevel(0)
    hist["rv"] = hist.dv15/hist.median15
    hist["gap"] = (hist.o0/old.close-1).where(cal.full[hist.day.to_numpy()-1])
    hist["early"] = hist.c14/hist.o0-1
    hist["breakout"] = hist.c4.gt(hist.o0) & hist.c14.gt(hist.h5)
    hist["ready"] = hist.c14.ge(10.) & hist.cap15.ge(1) & hist.dv15.notna()
    fields = "symbol day ready breakout gap early rv liquidity cap15 c14 dv15 bars".split()
    return hist.loc[hist.day.isin(stage), fields].rename(columns={"day": "i"}).reset_index(drop=True)


def identities(day_ids, quarter, events, grid, cal=CAL):
    ref = book(quarter)
    ordinal = cal.dates.to_numpy("datetime64[D]").astype("i8")
    selected = events[events.i.isin(day_ids)].copy()
    selected["symbol"], selected["sic"] = ref.symbols_for(selected.cik.to_numpy(), ordinal[selected.i])
    roster = pd.Index(sorted(set(ref.symbols)-set(FUNDS)))
    codes = ref.symbols.get_indexer(roster)+1
    known, sector = ref.resolve(codes[None, :], ordinal[day_ids, None])
    mask = (known > 0) & (sector > 0)
    g = grid[grid.i.isin(day_ids)].copy()
    s = roster.get_indexer(g.symbol)
    d = np.searchsorted(day_ids, g.i)
    g["cik"] = np.where(s >= 0, known[d, s], 0)
    g["issuer_ok"] = (s >= 0) & mask[d, s]
    g["large"] = g.issuer_ok & g.liquidity.ge(20e6)
    g["sec"] = g.ready & g.large & g.dv15.ge(500000.)
    g["quarter"] = quarter
    y = selected[selected.sic.gt(0) & selected.symbol.ne("")].sort_values(
        ["i", "symbol", "accession"]).drop_duplicates(["i", "symbol"])
    g = g.merge(y[["i", "symbol", "cik", "accession"]], how="left", on=["i", "symbol", "cik"],
                validate="1:1", sort=False)
    y = y.merge(g[["i", "symbol", "cik", "bars", "dv15", "large", "sec", "rv"]],
                on=["i", "symbol", "cik"], how="left", validate="1:1")
    counts = []
    for j, i in enumerate(day_ids):
        intent = selected[selected.i.eq(i)]
        available = g[g.i.eq(i)]
        quoted = y[y.i.eq(i)]
        counts.append(dict(date=cal.dates[i], quarter=quarter, filings=len(intent),
             located=int(intent.symbol.ne("").sum()), reported=int(intent.sic.gt(0).sum()),
             unique_links=len(quoted), in_vendor=int(quoted.bars.notna().sum()),
             price_obs=int(quoted.dv15.notna().sum()), liquid=int(quoted.large.eq(True).sum()),
             eligible=int(quoted.sec.eq(True).sum()), volume_shock=int((quoted.sec.eq(True) & quoted.rv.ge(2)).sum()),
             mapped_total=mask[j].sum(), vendor_total=len(available),
             recorded=available.bars.gt(0).sum(), morning=available.dv15.notna().sum(),
             liquid_total=available.large.sum(), eligible_total=available.sec.sum(),
             old_total=len(OLD), old_morning=(available.symbol.isin(OLD) & available.dv15.notna()).sum()))
    return g, counts


def select(g, *, days=DAYS, stage=STAGE):
    event = g.accession.notna()
    broad = g.sec & g.rv.ge(2)
    high = broad & g.early.gt(0) & event
    masks = {"N.up": high & g.gap.between(.02, .20),
             "N.down": high & g.gap.between(-.20, -.02),
             "N.break": broad & g.breakout & event,
             "X.65": g.ready & g.rv.ge(2) & g.breakout & g.symbol.isin(OLD),
             "X.sec": broad & g.breakout}
    chosen = []
    frequency = []
    for rule in RULES:
        m = masks[rule]
        ix = choose(g, m, g.rv).index
        chosen.append(g.loc[ix].assign(rule=rule))
        frequency.append(g[m].groupby("i").size().reindex(stage, fill_value=0).rename(rule))
    freqs = pd.concat(frequency, axis=1)
    freqs["date"] = days[stage]
    t = pd.concat(chosen, ignore_index=True)
    t["date"] = days[t.i]
    t["event"] = t.accession.fillna("")
    return t, freqs


def execute(t, name, scenario, sessions=DAYS[OBS]):
    """Iterate attributed net cash flows without using intraday proceeds."""
    initial = 10000. if scenario == "10k" else 30000.
    cash = equity = initial
    later = scenario in ("late", "stress_late")
    due = defaultdict(float)
    accounts, trades, skips = [], [], []
    orders = defaultdict(list)
    for z in t[t.rule.eq(name)].itertuples():
        orders[z.date].append(z)
    labels = dict(rule=name, scenario=scenario)
    for dt in sessions:
        cash += due.pop(dt, 0.)
        np.testing.assert_allclose(cash+sum(due.values()), equity, atol=1e-7, rtol=0.)
        start = cash
        pnl = 0.
        assert len(orders[dt]) <= 3
        for o in orders[dt]:
            qty = min(int(.90*(start/3)/o.c14), int(o.cap15))
            buy, vol = (o.o25, o.v25) if later else (o.o20, o.v20)
            row = dict(**labels, date=dt, symbol=o.symbol, event=o.event, cik=o.cik, qty=qty,
                       entry=25 if later else 20)
            if qty == 0 or not np.isfinite(buy):
                skips.append(dict(**row, reason="size" if qty == 0 else "missing_entry"))
                continue
            unavailable = not np.isfinite(o.x385)
            sell = o.last if unavailable else o.x385
            pair = PrintPair(buy, vol, sell, o.v385, 390 if unavailable else 385)
            assert buy > 0 and vol > 0 and sell > 0 and (unavailable or o.v385 > 0)
            debit, credit, fees = costs(qty, pair, scenario, "stock")
            if debit > start/3:
                skips.append(dict(**row, reason="budget"))
                continue
            cash -= debit
            due[settle(dt)] += credit
            gross, com, reg, spread, slip, haircut = fees
            net = credit-debit
            trades.append(dict(**row, outage=int(unavailable), gross=gross, commission=com, regulatory=reg,
                        spread=spread, slip=slip, outage_cost=haircut, pnl=net, net_bp=net/(qty*buy)*1e4,
                        contribution=net/equity))
            pnl += net
        assert cash >= 0 and equity+pnl > 0
        accounts.append(dict(**labels, date=dt, nav=equity, settled=start, pnl=pnl, ret=pnl/equity))
        equity += pnl
    r = np.array([a["ret"] for a in accounts])
    wealth = np.cumprod(np.r_[1., 1+r])
    assert abs(equity-initial*wealth[-1]) < 1e-6
    summary = dict(**labels, sessions=len(r), signals=len(trades)+len(skips), trades=len(trades),
                   active=len({a["date"] for a in trades}), missed=len(skips),
                   unresolved=sum(a["outage"] for a in trades), total_pct=(wealth[-1]-1)*100,
                   net_usd=equity-initial, max_dd_pct=(wealth/np.maximum.accumulate(wealth)-1).min()*100,
                   ex_top_pct=(wealth[-1]/(1+r.max())-1)*100, ex_five_pct=(np.prod(1+np.sort(r)[:-5])-1)*100,
                   gross_usd=sum(a["gross"] for a in trades))
    return summary, accounts, trades, skips


def run(root=OUT):
    prepare()
    raw = pd.read_parquet(DEST/"intraday.parquet")
    panel = features(raw)
    filings = overnight(headers())
    panels, stats = [], []
    for q, dates in [("2026q2", STAGE[DAYS[STAGE] < SWITCH]), ("2026q3", STAGE[DAYS[STAGE] >= SWITCH])]:
        grid, audit = identities(dates, q, filings, panel)
        panels.append(grid)
        stats.extend(audit)
    chosen, freq = select(pd.concat(panels, ignore_index=True))
    out = root/"test"
    coverage = pd.DataFrame(stats).merge(freq, on="date", validate="1:1")
    assert len(coverage) == len(STAGE)
    publish(coverage, out/"later_coverage.csv")
    publish(pd.read_csv(DEST/"counts.csv"), out/"later_quality.csv")
    labels = ["rule", "date", "symbol", "quarter", "cik", "event"]
    publish(chosen[labels], out/"later_orders.csv")
    # Orders have already been selected. Do not rank using print availability.
    records = raw.rename(columns={"day": "i"})["i symbol o20 o25 v20 v25 x385 v385 last".split()]
    fixed = chosen.merge(records, on=["i", "symbol"], how="left", validate="m:1")
    files(fixed, out, "later", DAYS[OBS])
    print("Later period", len(coverage), "full sessions,", len(chosen), "plans", flush=True)


def files(fixed, out, sample, sessions):
    summaries, accounts, trades, misses = [], [], [], []
    for name in RULES:
        for scenario in SCENARIOS:
            report, days, success, failures = execute(fixed, name, scenario, sessions)
            summaries.append(report)
            accounts.extend(days)
            trades.extend(success)
            misses.extend(failures)
    failed = "rule scenario date symbol event cik qty entry reason".split()
    publish(pd.DataFrame(summaries), out/f"{sample}_summary.csv", precision="%.14g")
    publish(pd.DataFrame(accounts), out/f"{sample}_daily.csv.gz", precision="%.16g")
    publish(pd.DataFrame(trades), out/f"{sample}_trades.csv.gz", precision="%.14g")
    publish(pd.DataFrame(misses, columns=failed), out/f"{sample}_missed.csv")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    run(**vars(cli.parse_args()))
