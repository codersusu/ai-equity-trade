"""Post-hoc transfer mechanism: explicit 400/600 counterflow vs unstated.

No strategy selection. Price returns through 15:55 use information not yet
known at the signal. Holdings reflect snapshots, not market transactions.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from fund_rules import load_panel
from ledger import CAL, WINDOWS
from notices import routes
from scoring import OUT, publish

IDS = ["source_row", "side", "symbol"]
PERIODS = ["develop", "validate", "test"]


def read(path):
    return pd.read_csv(path, low_memory=False, keep_default_na=False, na_values=[""],
                       float_precision="round_trip")


def details(root):
    labels = routes()[IDS+["flow_date", "effective_open", "route"]]
    days = read(root/"test/rebalance_volume.csv")
    group = labels.merge(days, on=IDS, how="left", validate="1:1")
    assert len(group) == len(days) and group.flow_date.eq(group.date).all()
    q = load_panel(WINDOWS["test"][1]).quotes["SPY"].open
    idx = CAL.dates.get_indexer(pd.to_datetime(group.date))
    assert idx.min() >= 0
    base = (q[idx, 385]/q[idx, 331]-1)*1e4
    group["residual_bp"] = group.o331_bp-base
    holdings = read(root/"test/manager_inventory.csv")
    keys = IDS+["date", "window"]
    group = group.merge(holdings[keys+["nine_L", "nine_usd"]], on=keys, how="left", validate="1:1")
    assert group.nine_usd.notna().sum() == holdings.nine_usd.notna().sum()
    assert group.nine_L.notna().sum() == holdings.nine_L.notna().sum()
    x = []
    for w in PERIODS:
        t = read(root/("test" if w == "test" else "validate")/w/"trades.csv.gz")
        x.append(t.loc[t.rule.isin(["P.add", "P.drop"])].copy())
    fills = pd.concat(x, ignore_index=True)
    fills["source_row"] = fills.event.astype(int)
    fills["side"] = fills.rule.str[2:]
    # P.drop was bought on the effective trading date, not the flow date.
    fills["book_date"] = fills.date
    fills["book_window"] = fills.window
    out = group.merge(fills[IDS+["book_date", "book_window", "pnl"]], on=IDS, how="left", validate="1:1")
    a = out[out.pnl.notna()]
    assert len(a) == len(fills) and a.book_date.eq(a.flow_date.where(a.side.eq("add"), a.effective_open)).all()
    return out[IDS+["date", "window", "route", "o331_bp", "residual_bp", "nine_L", "nine_usd",
                    "book_window", "book_date", "pnl"]]


def same_day(g):
    a = g[g.side.eq("add")]
    values = []
    for (window, day), part in a.groupby(["window", "date"]):
        missing = part.route.eq("not_stated")
        if not (missing.any() and (~missing).any()):
            continue
        row = dict(window=window, date=day)
        for group, subset in [("explicit", part[~missing]), ("unstated", part[missing])]:
            row[group+"_n"] = len(subset)
            for name, field in [("price", "residual_bp"), ("stock", "o331_bp"), ("fund", "nine_L")]:
                row[group+"_"+name+"_n"] = subset[field].count()
                row[group+"_"+name] = subset[field].mean()
        for name in ["price", "stock", "fund"]:
            row["gap_"+name] = row["explicit_"+name]-row["unstated_"+name]
        if np.isfinite(row["gap_price"]):
            np.testing.assert_allclose(row["gap_price"], row["gap_stock"], atol=1e-8)
        values.append(row)
    return pd.DataFrame(values)


def summarize(data):
    rows = []
    for period in [*PERIODS, "all"]:
        for side in ["add", "drop"]:
            both = data[data.side.eq(side)]
            cuts = {"all": both, "mid400": both[both.route.eq("mid400")],
                    "small600": both[both.route.eq("small600")]}
            if side == "add":
                cuts["explicit"] = both[~both.route.eq("not_stated")]
                cuts["not_stated"] = both[both.route.eq("not_stated")]
            for group, t in cuts.items():
                a = t if period == "all" else t[t.window.eq(period)]
                fills = t.loc[t.pnl.notna()] if period == "all" else t.loc[t.book_window.eq(period)]
                row = dict(window=period, side=side, group=group, events=len(a), dates=a.date.nunique(),
                           held=a.nine_usd.count(), opposite=a.nine_usd.lt(0.).sum(),
                           fills=len(fills), book_net_usd=fills.pnl.sum(min_count=1))
                for label in ["o331_bp", "residual_bp", "nine_L"]:
                    use = a[label].dropna()
                    row[label+"_n"] = len(use)
                    row[label+"_median"] = use.median() if len(use) else np.nan
                    row[label+"_mean"] = use.mean() if len(use) else np.nan
                rows.append(row)
    return pd.DataFrame(rows)


def run(root=OUT):
    data = details(root)
    pairs = same_day(data)
    tables = {"evidence": data, "same_day": pairs, "summary": summarize(data)}
    for label, table in tables.items():
        publish(table, root/"test"/f"transfer_{label}.csv", precision="%.14g")
    print("Coded events", len(data), "dates with both types of additions", len(pairs))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
