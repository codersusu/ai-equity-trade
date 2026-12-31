"""Extreme within-minute execution bounds on the already selected shares.

Not a model for the probability of transacting at a bar extreme. Both legs
receive an adverse price and the same friction schedule as the main study,
so this scenario may count some of the bid/ask spread twice. No resize.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from bars import MONTHS
from fund_rules import load_panel
from inputs import CACHE
from ledger import CAL, WINDOWS, ETF_CLASS, PrintPair, costs
from scoring import OUT, publish
from stock_rules import records
from stats import compounds


def worst_ticks(trades, funds):
    orders = trades.copy()
    orders["i"] = CAL.dates.get_indexer(orders.date)
    stocks = orders[orders.rule.str.startswith(("X.", "N."))]
    columns = ["i", "symbol", "h16", "l385"]
    batches = []
    for m, g in stocks.groupby(stocks.date.dt.strftime("%Y-%m")):
        assert m in MONTHS
        tape = records(m, "opening")[columns]
        keys = g[["i", "symbol"]].drop_duplicates()
        batches.append(keys.merge(tape, how="left", validate="1:1"))
    extremes = pd.concat(batches, ignore_index=True).set_index(["i", "symbol"], verify_integrity=True)
    stats = []
    for r in orders.itertuples():
        if r.outage or r.rule in ("P.add", "P.drop"):
            continue
        category = ETF_CLASS.get(r.symbol, "stock")
        if category != "stock":
            tape = funds.quotes[r.symbol]
            high = tape.high[r.i, r.entry_min]
            low = tape.low[r.i, r.exit_min]
        else:
            assert r.entry_min == 16 and r.exit_plan == 385
            high, low = extremes.loc[(r.i, r.symbol)]
        assert np.isfinite(high) and np.isfinite(low)
        raw_open = r.notional/r.qty
        raw_leave = (r.notional+r.gross)/r.qty
        assert high >= raw_open-1e-8 and 0 < low <= raw_leave+1e-8
        entry_bp = (high/raw_open-1)*1e4
        exit_bp = (1-low/raw_leave)*1e4
        pair = PrintPair(high, np.nan, low, np.nan, r.exit_min)
        debit, credit, _ = costs(r.qty, pair, "base", category)
        loss = credit-debit-r.pnl
        assert loss < 1e-6
        stats.append(dict(rule=r.rule, date=r.date, pnl=r.pnl,
                          entry_bp=entry_bp, exit_bp=exit_bp, change=loss))
    return pd.DataFrame(stats)


def summarize(orders, swap, r):
    nav = 30_000*(1+r).cumprod().shift(1, fill_value=1.)
    shift = swap.groupby("date").change.sum().reindex(r.index, fill_value=0.)/nav
    usable = len(swap)
    return dict(orders=len(orders), covered=usable, outages=int(orders.outage.sum()),
                median_entry_bp=swap.entry_bp.median(), median_exit_bp=swap.exit_bp.median(),
                p90_entry_bp=swap.entry_bp.quantile(.9), p90_exit_bp=swap.exit_bp.quantile(.9),
                covered_base_usd=swap.pnl.sum(min_count=1), covered_loss_usd=-swap.change.sum(min_count=1),
                total_pct=100*compounds(r), stress_pct=100*compounds(r+shift) if usable else np.nan)


def run(root=OUT):
    ledger = pd.read_parquet(CACHE/"runs"/"test"/"test_ledger.parquet")
    primary = root/"test"/"test"
    daily = pd.read_csv(primary/"daily.csv.gz", index_col="date", parse_dates=True)
    lookup = load_panel(WINDOWS["test"][1])
    swap = worst_ticks(ledger, lookup)
    out = []
    for rule in sorted(ledger.rule.unique()):
        one = summarize(ledger[ledger.rule == rule], swap[swap.rule == rule], daily[rule+"/base"])
        out.append(dict(rule=rule, **one))
    publish(pd.DataFrame(out), root/"test"/"bar_extremes.csv")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    run(**vars(cli.parse_args()))
