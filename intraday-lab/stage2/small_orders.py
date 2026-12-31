"""Supplementary current Rule 605 dollar buckets, including odd lots.

Use Aug-Oct 2026 solely to gauge coverage and cost scales. These are pooled
venue summaries long after the last P&L date, not historical fill inputs.
The ODD-only slice is a diagnostic: the exchange lot standard may vary.
"""
import argparse
from contextlib import chdir
from pathlib import Path

import numpy as np
import pandas as pd

from inputs import CACHE, PARENT
from pools import EQUITY
from scoring import OUT, publish
import execution_data
import sources
from stats import compounds


def aggregate(data):
    x = data.copy()
    keys = ["Symbol", "OrderSize", "type"]
    x["passive"] = x.OrderType.isin(["LNNNN", "LNYNN"])
    x["quote_width"] = 1e4*x.ExctdOrderAvgQuotSprd/x.ExctdOrderMidPtAvg
    x["eff_width"] = 1e4*x.AvgEffctvSprdPct
    for col in ["quote_width", "eff_width"]:
        x[col+"_weight"] = x.done.where(x[col].notna() & (x.done > 0), 0)
        x[col+"_weighted"] = x[col]*x[col+"_weight"]
    out = x.groupby(keys, observed=True).agg(
        orders=("CvrdOrderCnt", "sum"), shares=("CvrdOrderQty", "sum"),
        traded=("done", "sum"), fast=("fast", "sum"),
        filled=("FilledOrderCnt", lambda a: a.sum(min_count=1)), passive=("passive", "all"),
        quote_value=("quote_width_weighted", "sum"), quote_qty=("quote_width_weight", "sum"),
        eff_value=("eff_width_weighted", "sum"), eff_qty=("eff_width_weight", "sum"))
    out["effective_bp"] = out.eff_value/out.eff_qty
    out["approx_quoted_bp"] = out.quote_value/out.quote_qty
    out["executed_shares_pct"] = 100*out.traded/out.shares
    out["executed_lt10ms_pct"] = 100*out.fast/out.traded
    out["any_fill_orders_pct"] = (100*out.filled/out.orders).where(out.passive)
    return out


def check_original(agg):
    keys = ["Symbol", "OrderSize", "type"]
    prev = pd.read_csv(PARENT/"results/execution_605.csv").set_index(keys)
    columns = ["orders", "shares", "executed_shares_pct", "any_fill_orders_pct",
               "approx_quoted_bp", "effective_bp", "executed_lt10ms_pct"]
    x = agg.loc[prev.index, columns]
    np.testing.assert_allclose(x.values, prev[columns].values, atol=6e-7, rtol=2e-10)
    return len(x)


def orders(table, status):
    main = table[table.outage == 0].merge(status, how="left", on=["rule", "symbol", "date"], validate="1:1")
    funds = main.symbol.isin(EQUITY)
    # This restriction exists only in this post-period diagnostic. Never
    # condition a backtest on the survival of a symbol or its later CIK.
    ok = (main.cik.gt(0) & main.last_symbol_diff.eq(False) & main.missing_final_tape.eq(False))
    assert main.cik.isna().eq(funds).all()
    main["identity_ok"] = funds | ok
    enter = main.notional.to_numpy()
    leave = (main.notional+main.gross).to_numpy()
    main["model_half_bp"] = 1e4*main.spread/(enter+leave)
    a = main[["rule", "date", "symbol", "identity_ok", "qty", "model_half_bp"]].rename(columns={"symbol": "Symbol"})
    both = pd.concat([a.assign(usd=enter), a.assign(usd=leave)], ignore_index=True)
    both["OrderSize"] = pd.cut(both.usd, [1000, 5000, 10_000, 20_000, 50_000], right=False,
                              labels=[1000, 5000, 10_000, 20_000]).astype(float)
    both.loc[~both.identity_ok, "OrderSize"] = np.nan
    return both


def link(legs, summaries):
    results = []
    for token, stats in summaries.groupby(level="type"):
        report = stats.droplevel("type").reset_index()
        pair = legs.merge(report, how="left", on=["Symbol", "OrderSize"], validate="m:1")
        for rule, subset in pair.groupby("rule"):
            for label, obs in [("all", subset), ("under_100", subset[subset.qty < 100])]:
                small = obs[obs.orders > 0]
                bid = small.effective_bp/2
                quoted = small.approx_quoted_bp/2
                if token == "market":
                    cost = ((bid-small.model_half_bp).clip(lower=0)*small.usd/10000).sum(min_count=1)
                else:
                    cost = np.nan
                results.append(dict(rule=rule, type=token, sample=label, legs=len(obs),
                        excluded_identity=int((~obs.identity_ok).sum()), matches=len(small),
                        effective_matches=int(bid.count()), median_reference_orders=small.orders.dropna().median(),
                        median_model_half_bp=small.model_half_bp.dropna().median(),
                        median_quote_half_bp=quoted.dropna().median(), median_effective_half_bp=bid.dropna().median(),
                        p90_effective_half_bp=bid.quantile(.9), positive_floor_extra_usd=cost,
                        median_executed_shares_pct=small.executed_shares_pct.dropna().median(),
                        median_any_fill_pct=small.any_fill_orders_pct.dropna().median(),
                        median_lt10ms_pct=small.executed_lt10ms_pct.dropna().median()))
    return pd.DataFrame(results)


def update_spread(legs, pooled, trades, daily):
    # This counterfactual is NOT an investable return. Keep today's reported
    # spread in place of the old half-spread only where an order maps. Keep
    # quantities, slippage, commissions, outage assumptions and all other costs.
    market = pooled.xs("market", level="type").reset_index()
    joined = legs.merge(market, on=["Symbol", "OrderSize"], how="left", validate="m:1")
    half = .5*joined.effective_bp.clip(lower=0)
    joined["change"] = (half-joined.model_half_bp)*joined.usd/10000
    rows = []
    for label, x in joined.groupby("rule"):
        net = daily[label+"/base"]
        nav = (1+net).cumprod().shift(1, fill_value=1.)*30_000
        changes = x.groupby("date").change.sum().reindex(net.index, fill_value=0.)
        commissions = trades[trades.rule == label].groupby("date").commission.sum().reindex(
            net.index, fill_value=0.)
        alt = net-changes/nav
        has = x.change.notna()
        rows.append(dict(rule=label, quoted_legs=len(x), effective_matches=int(has.sum()),
            matched_notional_pct=100*x.loc[has, "usd"].sum()/x.usd.sum(),
            above=int(x.change.gt(0).sum()), below=int(x.change.lt(0).sum()),
            difference_usd=changes.sum(), full_charge_pct=100*compounds(net),
            replaced_pct=100*compounds(alt), also_waive_commission_pct=100*compounds(alt+commissions/nav),
            ex_best_five_pct=100*compounds(alt.drop(alt.nlargest(5).index))))
    return pd.DataFrame(rows)


def run(root=OUT, download=False):
    stage = root/"test"
    raw = pd.read_parquet(CACHE/"runs"/"test"/"test_ledger.parquet")
    use = ["date", "rule", "symbol", "cik", "last_symbol_diff", "missing_final_tape"]
    status = pd.read_csv(stage/"stock_links.csv.gz", parse_dates=["date"], usecols=use, keep_default_na=False)
    status = status[status.date >= "2023-01-01"]
    legs = orders(raw, status)
    symbols = set(legs.Symbol) | set(pd.read_csv(PARENT/"stocks.csv").symbol)
    symbols.update(["SPY", "IWM", "QQQ"])
    with chdir(PARENT):
        sources.verify(not download, ["costs"])
        data = execution_data.read_files(symbols)
    pooled = aggregate(data)
    print("Reconciled", check_original(pooled), "reference buckets", flush=True)
    daily = pd.read_csv(stage/"test/daily.csv.gz", index_col="date", parse_dates=True,
                        float_precision="round_trip")
    publish(update_spread(legs, pooled, raw, daily), stage/"spread_replacement.csv")
    pooled_report = link(legs, pooled).assign(lots="ODD+ROUND")
    odd = aggregate(data[data.LotSizeFlag == "ODD"])
    odd_report = link(legs, odd).assign(lots="ODD_only")
    combined = pd.concat([pooled_report, odd_report], ignore_index=True)
    publish(combined, stage/"modern_venues.csv")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    cli.add_argument("--download", action="store_true")
    run(**vars(cli.parse_args()))
