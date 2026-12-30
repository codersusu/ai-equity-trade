"""Rule 605 linkage to fixed US orders. No changes to order selection.

A market center reports the full effective spread in dollars/share. A buy
and sell charged that venue's monthly half-spread each cost q * effective
spread. Use the actual entry + exit notionals to express a per-side bp.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from inputs import CACHE, HOME
from market_quality import DEST
from scoring import OUT, publish


def bucket(q):
    return np.select([(q >= a) & (q < b) for a, b in
                     [(100, 500), (500, 2000), (2000, 5000), (5000, 10000)]],
                     [21, 22, 23, 24], default=0)


def venue_link(trades, center, lag):
    orders = trades.copy()
    orders["month"] = (orders.date.dt.to_period("M")-lag).astype(str)
    orders["bucket"] = bucket(orders.qty)
    data = []
    pin = pd.read_csv(HOME/"quality_inputs.csv").set_index(["month", "center"])
    for month, piece in orders.groupby("month"):
        basename = f"{month}-{center}"
        check = pd.read_csv(DEST/f"{basename}.csv").set_index(["month", "center"])
        pd.testing.assert_frame_equal(check, pin.loc[[(month, center)]])
        stats = pd.read_parquet(DEST/f"{basename}.parquet")
        assert len(stats) == pin.loc[(month, center), "usable"]
        data.append(piece.merge(stats, on=["symbol", "bucket"], how="left", validate="m:1"))
    x = pd.concat(data, ignore_index=True)
    total = x.notional*2+x.gross
    x["matched"] = x.effective.notna()
    x["model_half"] = (x.spread/total*1e4).where(x.matched)
    x["observed_half"] = x.effective*x.qty/total*1e4
    x["over"] = (x.observed_half > x.model_half).astype(float).where(x.matched)
    x["executed_share"] = x.exec_shares/x.received
    x["fast_share"] = x.fast/x.exec_shares
    x["floor_cost"] = (x.effective*x.qty-x.spread).clip(lower=0).fillna(0.)
    return x


def summarize(x, center, lag):
    m = x[x.matched]
    return dict(center=center, months_lag=lag, orders=len(x), under_100=int(x.qty.lt(100).sum()),
                ge_10k=int(x.qty.ge(10_000).sum()), matches=len(m),
                share_coverage_pct=100*m.qty.sum()/x.qty.sum(),
                coverage_pct=100*len(m)/len(x),
                median_reported_orders=m.orders.median(),
                median_model_half_bp=m.model_half.median(),
                median_effective_half_bp=m.observed_half.median(),
                p90_effective_half_bp=m.observed_half.quantile(.9),
                negative_effective=int((m.effective < 0).sum()),
                above_model_pct=100*m.over.mean(),
                median_executed_pct=100*m.executed_share.median(),
                median_fast_given_executed_pct=100*m.fast_share.median(),
                additional_usd=x.floor_cost.sum(), net_after_floor_usd=(x.pnl-x.floor_cost).sum())


def report(trades, folder):
    rows, totals = [], []
    for lag in (0, 2):
        joined = []
        for center in ("NITE", "TCDRG"):
            x = venue_link(trades, center, lag)
            joined.append(x[["rule", "date", "symbol", "pnl", "matched", "floor_cost"]]
                          .set_index(["rule", "date", "symbol", "pnl"]))
            for name, g in x.groupby("rule"):
                rows.append(dict(rule=name, **summarize(g, center, lag)))
        both = joined[0].join(joined[1], how="outer", lsuffix="_n", rsuffix="_c", validate="1:1")
        assert len(both) == len(trades) and both.notna().all().all()
        both["extra"] = both[["floor_cost_n", "floor_cost_c"]].max(axis=1)
        for k, g in both.reset_index().groupby("rule"):
            totals.append(dict(rule=k, months_lag=lag, orders=len(g), both=int((g.matched_n & g.matched_c).sum()),
                               either=int((g.matched_n | g.matched_c).sum()), net_usd=g.pnl.sum(),
                               additional_usd=g.extra.sum(), stress_usd=(g.pnl-g.extra).sum()))
    publish(pd.DataFrame(rows), folder/"venues.csv")
    publish(pd.DataFrame(totals), folder/"spread_floor.csv")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    options = cli.parse_args()
    ledger = pd.read_parquet(CACHE/"runs"/"test"/"test_ledger.parquet")
    report(ledger, options.out/"test")
