"""Descriptive timing and market controls for the same instrument and weekday.

All target dates and dollar weights come from the original account ledger.
A selected security is held fixed across the prior weeks. No replacement,
shorting, execution assumption on the control, new rule or admission.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from fund_rules import load_panel
from issuers import ORD, load_issuers
from ledger import CAL, WINDOWS, window_days
from mechanisms import DAYS, WINDOWS_USED, load_trades
from pools import GROUPS
from scoring import OUT, publish
from stock_rules import records
from cycle import turn

RULES = ["B.3", "B.12", "B.30", "B.39", "M.QQQ",
         "N.up", "N.down", "N.break", "N.eps", "N.buy"]
KEYS = ["date", "rule", "symbol"]
UNIT = ["i", "symbol"]
DRAWS = 20_000
BLOCK = 20


def enrolled(root):
    t = load_trades(root, WINDOWS_USED)
    t = t.loc[t.rule.isin(RULES)].copy()
    t = t.sort_values(KEYS).reset_index(drop=True)
    assert not t.duplicated(KEYS).any() and set(t.rule) == set(RULES)
    t["trade"] = t.index
    t["stock"] = t.rule.str.startswith("N.")
    t["i"] = DAYS.get_indexer(t.date)
    assert (t.i >= 0).all() and CAL.full[t.i].all()
    # Robust even for zero P&L, and independently checkable from posted cents.
    navigation = t.groupby(["window", "rule", "date"], sort=True).pnl.sum()
    nav = 30_000 + navigation.groupby(level=[0, 1]).cumsum()-navigation
    t["weight"] = t.notional/nav.reindex(pd.MultiIndex.from_frame(t[["window", "rule", "date"]])).values
    np.testing.assert_allclose(t.net_bp*t.weight, 1e4*t.contribution, atol=1e-8)
    links = pd.read_csv(root/"test/stock_links.csv.gz", parse_dates=["date"],
                        keep_default_na=False, na_values=[""])
    t = t.merge(links[KEYS+["cik"]], how="left", on=KEYS, validate="1:1", sort=False)
    assert t.cik.notna().equals(t.stock)
    assert not t.stock.any() or t.loc[t.stock, "cik"].gt(0).all()
    return t


def target_dates(t):
    frames = []
    for lag in range(5):
        d = t["date"]-pd.Timedelta(days=7*lag)
        dates = DAYS.get_indexer(d)
        ok = (dates >= 0) & (d >= "2015-01-01") & CAL.full[np.maximum(0, dates)]
        z = t.loc[ok].copy()
        z["lag"] = lag
        z["i"] = dates[ok]
        frames.append(z)
    out = pd.concat(frames, ignore_index=True)
    assert out.lag.eq(0).sum() == len(t)
    return out


def stock_marks(wanted, book):
    keys = wanted[UNIT].drop_duplicates()
    parts = []
    for month, request in keys.groupby(DAYS[keys.i].strftime("%Y-%m")):
        o = records(month, "opening")[UNIT+["o16", "t385", "x385", "c14"]]
        d = records(month, "daily")[UNIT+["dv15"]]
        part = request.merge(o, how="left", on=UNIT, validate="1:1")
        parts.append(part.merge(d, how="left", on=UNIT, validate="1:1"))
    result = pd.concat(parts, ignore_index=True)
    identity = book.identity
    sid = identity.symbols.get_indexer(result.symbol)+1
    cik, sic = identity.resolve(sid, ORD[result.i])
    result["issuer"] = cik
    signal = pd.MultiIndex.from_frame(book.events[UNIT].drop_duplicates())
    result["quiet"] = ~pd.MultiIndex.from_frame(result[UNIT]).isin(signal)
    ready = result.dv15.ge(500_000) & result.c14.ge(10.) & (sic > 0) & (cik > 0)
    ratio = (result.x385/result.o16-1)*1e4
    result["stock_bp"] = ratio.where(ready & result.t385.eq(385))
    return result[UNIT+["issuer", "quiet", "stock_bp"]]


def observations(grid, funds, book):
    e = grid[grid.stock].copy()
    assert e.entry_plan.eq(16).all() and e.exit_plan.eq(385).all()
    e = e.merge(stock_marks(e, book), on=UNIT, how="left", validate="m:1")
    assert e.loc[e.lag.eq(0), "issuer"].eq(e.loc[e.lag.eq(0), "cik"]).all()
    assert not e.loc[e.lag.eq(0), "quiet"].any()
    e["asset"] = e.stock_bp.where(e.cik.eq(e.issuer) & (e.quiet | e.lag.eq(0)))

    def measure(symbol, frame):
        a = funds.quotes[symbol].open
        return 1e4*(a[frame.i, frame.exit_plan]/a[frame.i, frame.entry_plan]-1)

    g = grid[~grid.stock].copy()
    move = np.stack([funds.quotes[s].close[:, 59]/funds.quotes[s].close[:, 0]-1
                     for s in GROUPS["core"]])
    b = g.rule.str.startswith("B.")
    assert g.loc[b, "entry_plan"].eq(61).all() and g.loc[~b, "entry_plan"].eq(5).all()
    signal = np.where(b, (move[:, g.i] > 0).all(axis=0), turn(DAYS)[g.i])
    assert signal[g.lag.eq(0)].all()
    certain = np.isfinite(move[:, g.i]).all(axis=0) | ~b
    g["asset"] = np.nan
    for symbol, sub in g.groupby("symbol"):
        g.loc[sub.index, "asset"] = measure(symbol, sub)
    g["asset"] = g.asset.where(certain & (g.lag.eq(0) | ~signal))

    cols = ["trade", "lag", "i", "entry_plan", "exit_plan", "asset"]
    all_rows = pd.concat([e[cols], g[cols]], ignore_index=True)
    all_rows["market"] = measure("SPY", all_rows)
    return all_rows.dropna(subset=["asset", "market"])


def controls(trades, samples):
    today = samples[samples.lag.eq(0)].set_index("trade")
    earlier = samples[samples.lag.gt(0)].copy()
    assert not earlier.duplicated(["trade", "lag"]).any()
    earlier["mask"] = 2**(earlier.lag-1)
    means = earlier.groupby("trade").agg(references=("lag", "size"), prior_mask=("mask", "sum"),
                                        prior_bp=("asset", "mean"), prior_spy_bp=("market", "mean"))
    z = trades.set_index("trade").join(means)
    z["event_spy_bp"] = today.market
    z["event_bp"] = today.asset
    z["exact"] = z.exit_min.eq(z.exit_plan) & z.entry_min.eq(z.entry_plan) & z.outage.eq(0)
    k = z.exact & z.event_bp.notna()
    np.testing.assert_allclose(z.loc[k, "gross_bp"], z.loc[k, "event_bp"], atol=1e-6)
    for col in ["references", "prior_mask"]:
        z[col] = z[col].fillna(0).astype(int)
    ok = k & z.references.ge(2)
    z["matched"] = ok
    z["timing_bp"] = (z.net_bp-z.prior_bp).where(ok)
    z["adjusted_bp"] = (z.timing_bp-z.event_spy_bp+z.prior_spy_bp).where(ok)
    z.loc[~ok, ["prior_bp", "prior_spy_bp", "event_spy_bp"]] = np.nan
    return z[["window", *KEYS, "cik", "pnl", "weight", "gross_bp", "net_bp", "exact", "prior_mask",
              "references", "matched", "prior_bp", "event_spy_bp", "prior_spy_bp", "timing_bp",
              "adjusted_bp"]].reset_index(drop=True)


def bands(s, dates, stock):
    n = len(dates)
    count = (n+BLOCK-1)//BLOCK
    starts = np.random.default_rng([20261231, n, BLOCK]).integers(n, size=(DRAWS, count))
    num = np.arange(BLOCK)
    locs = dates.get_indexer(s.date)
    assert locs.min() >= 0
    data = (s.weight*s.adjusted_bp).to_numpy()
    firms = np.array([], dtype=int)
    if stock:
        firms, ids = pd.factorize(s.cik, sort=True)
        assert firms.min() >= 0
        m = len(ids)
        firm_rng = np.random.default_rng([20261231, n, m])
    times, joint = [], []
    for part in np.split(starts, DRAWS//200):
        take = ((part[:, :, None]+num) % n).reshape(len(part), -1)[:, :n]
        # Counts on the two dimensions are independent. Shared issuer/date
        # clusters always receive the same multiplicity across records.
        def multiplicity(draw, size):
            wide = draw+np.arange(len(part))[:, None]*size
            return np.bincount(wide.ravel(), minlength=len(part)*size).reshape(len(part), size)
        daily = multiplicity(take, n)[:, locs]*data[None, :]
        times.extend(daily.sum(axis=1)/n)
        if stock:
            freq = multiplicity(firm_rng.integers(m, size=(len(part), m)), m)
            joint.extend((daily*freq[:, firms]).sum(axis=1)/n)
    q = [.025, .975]
    return (*np.quantile(times, q), *(np.quantile(joint, q) if stock else [np.nan, np.nan]))


def summaries(t):
    rows = []
    for (w, rule), x in t.groupby(["window", "rule"], sort=True):
        paired = x.loc[x.matched]
        dates = DAYS[window_days(w)]
        stock = rule.startswith("N.")
        assert len(paired) and paired.date.nunique() > 10
        a, b, c, d = bands(paired, dates, stock)
        def scaled(values):
            return (paired.weight*values).sum()/len(dates)
        rows.append(dict(window=w, rule=rule, sessions=len(dates), trades=len(x), paired=len(paired),
            days=paired.date.nunique(), issuers=paired.cik.nunique(), paired_usd=paired.pnl.sum(),
            missing_usd=x.loc[~x.matched, "pnl"].sum(), avg_prior=paired.references.mean(),
            matched_net_bp=scaled(paired.net_bp), prior_bp=scaled(paired.prior_bp),
            timing_bp=scaled(paired.timing_bp), common_bp=scaled(paired.event_spy_bp-paired.prior_spy_bp),
            adjusted_bp=scaled(paired.adjusted_bp), low_bp=a, high_bp=b, both_low_bp=c, both_high_bp=d))
    return pd.DataFrame(rows)


def run(root=OUT):
    trades = enrolled(root)
    grid = target_dates(trades)
    end = WINDOWS["test"][1]
    obs = observations(grid, load_panel(end), load_issuers(end))
    paired = controls(trades, obs)
    publish(paired, root/"test/weekday_pairs.csv.gz", precision="%.14g")
    publish(summaries(paired), root/"test/weekday_summary.csv", precision="%.14g")
    print("Matched", int(paired.matched.sum()), "of", len(trades), "original fills")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
