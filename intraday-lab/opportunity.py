"""Post-holdout retail economics for B.S, with explicit counterfactuals."""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd

from account import replay, ALL
from market import OUT, screen_history
from run import SPLIT
from signals import screens
from sources import RAW, fetch
from stats import performance, compounds, circular

T_BILL = dict(file="tbill.csv", scope="bytes",
              sha256="7de81d89826b3767a9a635f843d2bce5ca2ab3c01440a1d673c5d8807ddcbd25",
              url="https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS3MO&cosd=2023-12-01&coed=2026-12-22")
SHOCK = pd.Timestamp("2025-04-09")
FEE = 99
START, END = SPLIT["B"][2]


def carry():
    # Day t accrues to t+1 using the most recent observation strictly before t.
    quotes = pd.read_csv(RAW / T_BILL["file"], index_col=0, parse_dates=True).DGS3MO
    dates = pd.date_range(START, END, inclusive="left")
    prior = quotes.dropna().reindex(dates - pd.Timedelta(days=1), method="ffill")
    if prior.isna().any() or quotes.index.has_duplicates or not quotes.index.is_monotonic_increasing:
        raise ValueError("Invalid US Treasury proxy")
    return compounds((prior/36500).to_numpy())


def spread_cost(t):
    table = pd.read_csv(OUT / "execution_605.csv")
    v = table[table.type.eq("market")].set_index(["Symbol", "OrderSize"])
    def adjustment(z, field):
        saving = 0.
        for nominal in (z.qty*z.entry, z.qty*z.exit):
            key = max(k for k in (1000, 5000, 10000, 20000) if k <= nominal < 50000)
            saving += nominal * (.5-.5*v.loc[(z.symbol, key), field])/1e4
        return saving
    return pd.DataFrame({k: t.apply(lambda z: adjustment(z,k), axis=1)
                         for k in ["approx_quoted_bp", "effective_bp"]})


def event(book, trade):
    # A clock-time decomposition, not an estimate of causal event impact.
    index = book.cal.dates.get_loc(SHOCK)
    rows = []
    for fund in sorted(book.raw):
        t, p = book.raw[fund]
        t0 = book.starts[index]
        cutoffs = [10*3600+30*60+15, 13*3600, 13*3600+30*60, 15*3600+55*60+15]
        stamps = [s - 9*3600 - 30*60 for s in cutoffs]
        use = np.searchsorted(t, t0 + np.asarray(stamps))
        assert np.all(t[use] <= t0 + np.asarray(stamps) + 12)
        if fund == trade.symbol:
            assert np.isclose(trade.entry, p[use[0]]) and np.isclose(trade.exit, p[use[-1]])
        for i,j in [(0,1), (1,2), (2,3), (0,3)]:
            rows.append(dict(date=SHOCK.date(), symbol=fund,
                             entry_sec=int(t[use[i]]-t0), exit_sec=int(t[use[j]]-t0),
                             interval_pct=(p[use[j]]/p[use[i]]-1)*100,
                             contribution_to_full_pct=(p[use[j]]-p[use[i]])/p[use[0]]*100))
    pd.DataFrame(rows).to_csv(OUT/"policy_day.csv", index=False, float_format="%.8g")


def concentration(d, t):
    x = d.ret
    best, worst = x.nlargest(5).index, x.nsmallest(5).index
    modes = {"observed": [], "drop_policy_day": [SHOCK], "drop_top5": best,
             "drop_bottom5": worst, "drop_both5": best.union(worst)}
    delta = spread_cost(t)
    rows = []
    for label, days in modes.items():
        y = x.mask(x.index.isin(days), 0.)
        remaining = ~t.index.isin(days)
        g = t[remaining]
        gross = g.gross.sum()
        cost = gross-g.pnl.sum()
        vals = dict(case=label, trades=len(g), **performance(y), **circular(y),
                    gross_dollars_original_sizes=gross, costs_original_sizes=cost,
                    net_dollars_original_sizes=g.pnl.sum(), exposure_hours=(g.exit_sec-g.entry_sec).sum()/3600,
                    gross_vw_bp=gross/g.notional.sum()*1e4, cost_vw_bp=cost/g.notional.sum()*1e4,
                    net_vw_bp=g.pnl.sum()/g.notional.sum()*1e4)
        for k in delta.columns:
            day_change = delta[k].where(remaining, 0).reindex(d.index, fill_value=0)/d.nav
            vals[k+"_proxy_pct"] = 100*compounds(y + day_change)
        rows.append(vals)
    pd.DataFrame(rows).to_csv(OUT/"strength_tails.csv", index=False, float_format="%.9g")


def economic(book, intentions):
    interest = carry()
    results = []
    for s in ALL:
        if s.name not in ("base", "stress", "late", "stress_late", "10k"):
            continue
        for label in ["all", "without_policy_day"]:
            keep = [o for o in intentions if label=="all" or book.cal.dates[o.day] != SHOCK]
            run = replay(book, keep, START, END, s)
            d = run.daily
            if label == "all" and s.name=="base":
                t = run.trades.set_index("date")
                concentration(d, t)
                event(book, t.loc[SHOCK])
                monthly = d.resample("ME").agg(trades=("fills","sum"), pnl_usd=("pnl","sum"),
                                              ret=("ret",compounds))
                monthly.index = monthly.index.strftime("%Y-%m")
                monthly.to_csv(OUT/"strength_months.csv", float_format="%.9g", index_label="month")
            months = len(d.index.to_period("M").unique())
            fees = months * FEE
            gain = d.pnl.sum()
            passive = s.capital * interest
            results.append(dict(scenario=s.name, case=label, capital=s.capital, months=months,
                                trades=len(run.trades), net_pct=100*compounds(d.ret), net_usd=gain,
                                max_monthly_fee_usd=gain/months, data_fee_usd=fees,
                                less_data_usd=gain-fees, cash_proxy_pct=100*interest,
                                cash_proxy_usd=passive, no_interest_vs_cash_usd=gain-passive,
                                no_interest_vs_cash_less_data_usd=gain-passive-fees,
                                full_interest_vs_cash_less_data_usd=gain-fees))
    pd.DataFrame(results).to_csv(OUT/"opportunity.csv", index=False, float_format="%.9g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--offline", action="store_true")
    args = cli.parse_args()
    fetch(T_BILL, args.offline)
    data = screen_history()
    economic(data, screens(data)["B.S"])
