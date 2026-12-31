"""Dollar and return attribution at the originally funded share quantities.

Decompose commission into the amount that would still apply at $0.005
per share (same 1% cap and cent rounding), and the surcharge from the
$1 minimum per order. The fee add-back does not resize later orders.
Also report symmetric tail trimming alongside deletion of only winners.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from ledger import TIER, ETF_CLASS, cent, commission
from mechanisms import load_trades, WINDOWS_USED
from pool_effect import read_net
from scoring import OUT, publish
from stats import compounds


def minimum(qty, price):
    unit = cent(min(.01*qty*price, .005*qty))
    extra = commission(qty, price)-unit
    assert -1e-8 < extra <= 1.+1e-8
    return unit, extra


def line(t):
    half, slide = TIER[ETF_CLASS.get(t.symbol, "stock")][:2]
    shift = (half+slide)*1e-4
    buy = t.notional/t.qty*(1+shift)
    sale = (t.notional+t.gross)/t.qty*(1-shift-.005*t.outage)
    q1, floor1 = minimum(t.qty, buy)
    q2, floor2 = minimum(t.qty, sale)
    if abs(q1+q2+floor1+floor2-t.commission) > 1e-6:
        raise ValueError(f"{t.date} {t.symbol} inconsistent fee")
    return floor1+floor2


def account(w, rule, ret, table):
    wealth = 30_000*(1+ret).cumprod()
    initial = wealth.shift(1, fill_value=30_000.)
    d = table.groupby("date", sort=True).agg(
        pnl=("pnl", "sum"), minimum=("minimum", "sum"), gross=("gross", "sum"),
        commission=("commission", "sum"), entries=("symbol", "size"))
    d = d.reindex(ret.index, fill_value=0.)
    np.testing.assert_allclose(d.pnl/initial, ret, atol=1e-11)
    assert (d.minimum <= d.commission+1e-7).all()
    active = ret.loc[d.entries.gt(0)]
    # Display the two stress tests separately; neither is an estimator
    # of normal execution. Upper and lower sets cannot overlap.
    trim = min(len(active)//2, 5)
    ordered = active.sort_values(kind="stable")
    keep = ordered.iloc[trim:len(ordered)-trim]
    monthly = (1+ret).groupby(ret.index.to_period("M")).prod()-1.
    trailing = (1.+monthly).rolling(12).apply(np.prod, raw=True).dropna()-1.
    total = table.notional.sum()
    incurred = float(table.gross.sum()-table.pnl.sum())
    amount = float(d.minimum.sum())
    return dict(window=w, rule=rule, orders=len(table)*2,
        affected_round_trips=int(table.minimum.gt(1e-6).sum()),
        monthly_positive=int(monthly.gt(0).sum()), monthly_flat=int(monthly.eq(0).sum()),
        months=len(monthly), months_active=int(active.index.to_period("M").nunique()),
        rolling12_count=len(trailing), rolling12_positive=int(trailing.gt(0).sum()),
        rolling12_median_pct=trailing.median()*100, rolling12_min_pct=trailing.min()*100,
        best_month_pct=monthly.max()*100., worst_month_pct=monthly.min()*100.,
        symmetric_n_each=trim, ex_both_pct=compounds(keep)*100.,
        ticket_mean_usd=table.notional.mean(), commission_usd=d.commission.sum(),
        per_share_usd=d.commission.sum()-amount, minimum_usd=amount, all_costs_usd=incurred,
        minimum_pct_costs=100*amount/incurred if incurred else np.nan,
        minimum_bp=amount/total*1e4 if total else np.nan, gross_usd=d.gross.sum(), net_usd=d.pnl.sum(),
        original_pct=100*compounds(ret), without_minimum_pct=100*compounds(ret+d.minimum/initial),
        without_commission_pct=100*compounds(ret+d.commission/initial))


def run(root=OUT, periods=WINDOWS_USED):
    trades = load_trades(root, periods)
    trades["minimum"] = [line(t) for t in trades.itertuples()]
    reports = []
    for w in periods:
        table = read_net(root, w)
        for key in table:
            x = trades[trades.window.eq(w) & trades.rule.eq(key)]
            reports.append(account(w, key, table[key], x))
    return pd.DataFrame(reports)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    options = cli.parse_args()
    publish(run(options.root), options.root/"test"/"account_attribution.csv", precision="%.14g")
