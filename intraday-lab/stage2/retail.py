"""Economic interpretation, cash opportunity cost and selection stability.

Use only frozen paths. Applying a subscription charge or crediting overnight
interest to these paths does not resize historical orders. Neither a fund
nor a particular broker's credit program replicates a Treasury yield exactly.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from inputs import CACHE, obtain
from pools import all_daily
from scoring import OUT, publish
from stats import compounds

RATES = dict(file="DGS3MO.csv", bytes=13776,
    sha256="925ac6fd44f5d350dab6b60902fd3fa766718565b5fc012e1dd4872671adca08",
    url="https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS3MO&cosd=2022-12-01&coed=2026-03-31")
SHOCK = pd.Timestamp("2025-04-09")
CHARGE = 99.
BUDGET = 30_000.


def cash_factors(dates, download):
    rates = pd.read_csv(obtain(RATES, download), index_col=0, parse_dates=True).DGS3MO
    days = pd.date_range(dates[0], dates[-1], inclusive="left")
    prior = rates.dropna().reindex(days-pd.Timedelta(days=1), method="ffill")
    assert rates.index.is_unique and rates.index.is_monotonic_increasing and prior.notna().all()
    # Allocate each overnight to the *later* exchange date. No credentials
    # or fixed income positions. This is simply a rate comparator.
    idx = dates.searchsorted(days, side="right")
    factors = []
    for fraction in (0., .5, 1.):
        w = np.ones(len(dates))
        np.multiply.at(w, idx, 1+prior.to_numpy()*fraction/36500)
        factors.append(w)
    return np.array(factors)


def benchmark(dates, factors):
    bill = factors[-1].prod()
    data = all_daily()["SPY"].reindex(dates)
    x = (data.close+data.dividend)/data.close.shift()
    assert x.iloc[1:].notna().all() and data.split.eq(1.).all()
    return pd.DataFrame([dict(first=dates[0], last=dates[-1], benchmark=k,
                              sessions=len(dates), year_basis=365,
                              total_pct=100*(v-1), usd=BUDGET*(v-1),
                              annual_pct=100*(v**(365/(dates[-1]-dates[0]).days)-1))
                    for k, v in [("prior_DGS3MO", bill), ("SPY_gross_close_to_close", x.iloc[1:].prod())]])


def random_miss(ret, active):
    values = np.log1p(ret.loc[active]).to_numpy()
    k = int(np.ceil(len(active)*.05))
    if k == 0:
        return dict(miss_days=0, miss_p05_pct=np.nan, miss_median_pct=np.nan,
                    miss_p95_pct=np.nan, worst_omission_pct=np.nan)
    rng = np.random.default_rng([20261230, len(active)])
    drops = np.array([values[rng.choice(len(values), k, replace=False)].sum() for _ in range(5000)])
    low, med, high = 100*np.expm1(values.sum()-np.quantile(drops, [.95, .5, .05]))
    return dict(miss_days=k, miss_p05_pct=low, miss_median_pct=med, miss_p95_pct=high,
                worst_omission_pct=100*np.expm1(values.sum()-np.sort(values)[-k:].sum()))


def profitability(r, t, factors):
    active = pd.DatetimeIndex(t.date.unique()).sort_values()
    duration = (t.exit_min-t.entry_min).where(t.outage == 0)
    turnover = t.notional.sum()
    # Avoid double-counting hours when several positions overlap.
    held = 0
    for _, g in t[t.outage == 0].groupby("date"):
        intervals = np.zeros(390, dtype=bool)
        for a, b in zip(g.entry_min, g.exit_min, strict=True):
            intervals[a:b] = True
        held += intervals.sum()
    nav = (1+r).cumprod().shift(1, fill_value=1.)*BUDGET
    moves = t.pnl.sum()
    days = r.index
    months = days.to_period("M").nunique()
    credits = [(w*(1+r.to_numpy())).prod() for w in factors]
    months_first = ~days.to_period("M").duplicated()
    running = BUDGET
    for a, fee in zip(r.to_numpy(), months_first, strict=True):
        running = running*(1+a)-CHARGE*fee
    worst_volume = t[["buy_pct", "sell_pct"]].max(axis=1)
    thin = worst_volume > 1
    remove = t.loc[thin].groupby("date").contribution.sum().reindex(days, fill_value=0.)
    return dict(fills=len(t), active=len(active), months=months, complete_fills=int(t.outage.eq(0).sum()),
           median_minutes=duration.median(), market_hours=held/60,
           mean_intraday_allocation_pct=100*(duration*t.notional/nav.reindex(t.date).values).sum()/(390*len(days)),
           mean_notional_usd=t.notional.mean(), net_per_order_pair_usd=t.pnl.mean(),
           gross_w_bp=1e4*t.gross.sum()/turnover if turnover else np.nan,
           net_w_bp=1e4*moves/turnover if turnover else np.nan,
           net_per_active_day_usd=moves/len(active) if len(active) else np.nan,
           monthly_net_usd=moves/months, pnl_usd=moves, fee_99_ending_pnl_usd=running-BUDGET,
           hurdle_usd=BUDGET*(factors[-1].prod()-1),
           minus_cash_0_usd=BUDGET*(credits[0]-factors[-1].prod()),
           minus_cash_half_usd=BUDGET*(credits[1]-factors[-1].prod()),
           minus_cash_full_usd=BUDGET*(credits[2]-factors[-1].prod()),
           one_pct_buys=int((t.buy_pct > 1).sum()), one_pct_sells=int((t.sell_pct > 1).sum()),
           one_pct_either=int(thin.sum()), ten_pct_either=int((worst_volume > 10).sum()),
           hundred_pct_either=int((worst_volume > 100).sum()), one_pct_net_usd=t.loc[thin].pnl.sum(),
           ex_one_pct_pct=100*compounds(r-remove),
           late_sells=int(((t.exit_min > t.exit_plan) & (t.outage == 0)).sum()),
           shock_day_pct=100*r.loc[SHOCK], shock_usd=t.loc[t.date == SHOCK].pnl.sum(),
           ex_shock_pct=100*compounds(r.drop(SHOCK)), best=str(r.idxmax().date()),
           worst=str(r.idxmin().date()), **random_miss(r, active))


def stability(root):
    columns = ["rule", "active", "total_pct", "sharpe", "ex_five_pct", "net_bp", "signals", "missed"]
    paths = [root/"training.csv", root/"validate/validate/single.csv", root/"test/test/single.csv"]
    selection = pd.read_csv(root/"selection.csv")
    values = []
    for name, file in zip(["develop", "validate", "test"], paths, strict=True):
        x = pd.read_csv(file).set_index("rule")
        x = x[columns[1:]].rename(columns=lambda c: name+"_"+c)
        values.append(x)
    a = pd.concat(values, axis=1, verify_integrity=True).reset_index()
    a["family"] = a.rule.str[0]
    a["selected"] = a.rule.isin(selection.rule)
    assert a.selected.sum() == 4 and len(a) == 156
    reports = []
    for k, g in a.groupby("family"):
        p, v, t = [g[r+"_total_pct"].gt(0) for r in ["develop", "validate", "test"]]
        enough = np.logical_and.reduce([g[r+"_active"].ge(20) for r in ["develop", "validate", "test"]])
        sample = g.loc[enough]
        reports.append(dict(family=k, n=len(g), develop_pos=p.sum(), validate_pos=v.sum(),
            test_pos=t.sum(), dev_and_test=(p & t).sum(), validate_and_test=(v & t).sum(),
            all_positive=(p & v & t).sum(), ex5_positive=g.test_ex_five_pct.gt(0).sum(),
            twenty_each=len(sample), rank_corr_dev_test=sample.develop_sharpe.rank().corr(sample.test_sharpe.rank()),
            rank_corr_val_test=sample.validate_sharpe.rank().corr(sample.test_sharpe.rank())))
    publish(a, root/"test"/"single_paths.csv")
    publish(pd.DataFrame(reports), root/"test"/"single_stability.csv")


def run(root=OUT, download=False):
    stage = root/"test"
    daily = pd.read_csv(stage/"test/daily.csv.gz", index_col="date", parse_dates=True, float_precision="round_trip")
    r = daily.filter(regex="/base$")
    r.columns = r.columns.str.split("/").str[0]
    factors = cash_factors(r.index, download)
    info = benchmark(r.index, factors)
    publish(info, stage/"opportunity.csv")
    data = pd.read_parquet(CACHE/"runs"/"test"/"test_ledger.parquet")
    output = [dict(rule=k, **profitability(r[k], data[data.rule == k], factors)) for k in r]
    publish(pd.DataFrame(output), stage/"retail.csv")
    stability(root)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    cli.add_argument("--download", action="store_true")
    run(**vars(cli.parse_args()))
