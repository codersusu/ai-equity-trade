"""Independent evidence on the fixed trades in the stock re-ranking exercise.

Fills are held fixed. Neither missing reports nor a monthly execution
summary are used to reconstruct an investable alternative portfolio.
"""
import argparse
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

from cost_check import venue_link
from holdout_tape import ALTERNATIVES, details
from inputs import sha
from scoring import OUT, publish
from turnover_io import read, orders, RULES, POOLS, PIN, FOLDER, GROUP, TRIP
from venue_check import assemble, lookup
from venue_data import locations

CENTERS = {"n": "NITE", "c": "TCDRG"}
LAGS = (0, 2)


def records(book):
    source = read(PIN)
    rows = []
    for r in source.itertuples():
        path, mark = locations(r.file, FOLDER)
        expected = source[source.file.eq(r.file)].reset_index(drop=True)
        pd.testing.assert_frame_equal(expected, read(mark))
        assert sha(path) == r.panel_sha256 and r.center == "N"
        x = pd.read_parquet(path)
        assert len(x) == r.minutes and x.date.dt.strftime("%Y-%m").eq(r.month).all()
        prices = lookup(assemble([x.assign(center="N")]))
        for order in book[book.month.eq(r.month)].itertuples():
            rows.append({**{k: getattr(order, k) for k in TRIP}, **details(order, prices)})
    assert len(rows) == len(book)
    return pd.DataFrame(rows)


def penalties(book):
    order = book.set_index(TRIP, verify_integrity=True)
    data = pd.DataFrame(index=order.index)
    for lag in LAGS:
        tags = []
        for short, name in CENTERS.items():
            label = short+str(lag)
            raw = venue_link(book, name, lag).set_index(TRIP, verify_integrity=True)
            assert len(raw) == len(order) and raw.index.isin(order.index).all()
            data["half_"+label] = raw.observed_half
            data["extra_"+label] = raw.floor_cost
            assert data["extra_"+label].notna().all()
            tags.append(label)
        data["fee"+str(lag)] = data[["extra_"+k for k in tags]].max(axis=1)
        data["coverage"+str(lag)] = data[["half_"+k for k in tags]].count(axis=1)
    return data.reset_index()


def controls(d, root):
    """Stop unless the independently acquired original comparison agrees."""
    prices = read(root/"test/trf_same.csv.gz")
    prices["date"] = pd.to_datetime(prices.date)
    original = d[d.pool.eq("original")]
    keys = ["rule", "date", "symbol"]
    a = original[original.outage.eq(0)].set_index(keys, verify_integrity=True).sort_index()
    b = prices[prices.rule.isin(RULES)].set_index(keys, verify_integrity=True).sort_index()
    pd.testing.assert_index_equal(a.index, b.index)
    common = ["qty", "entry_lag", "exit_lag", "enough12", "enough60", "gross_delta_bp"]
    np.testing.assert_allclose(a[common+["first_usd"]], b[common+["replaces_usd"]],
                               atol=1e-5, rtol=2e-8, equal_nan=True)
    fees = read(root/"test/spread_floor.csv").set_index(["rule", "months_lag"], verify_integrity=True)
    for rule in RULES:
        g = original[original.rule.eq(rule)]
        for lag in LAGS:
            f = fees.loc[rule, lag]
            cover = g["coverage"+str(lag)]
            assert len(g) == f.orders and cover.gt(0).sum() == f.either and cover.eq(2).sum() == f.both
            np.testing.assert_allclose(g["fee"+str(lag)].sum(), f.additional_usd, rtol=1e-7, atol=1e-5)
    print("Matched NYSE TRF records for", len(a), "trips and eight original fee comparisons", flush=True)


def subsets(t):
    direct = t[t.outage.eq(0)]
    five = direct.date.isin(t.groupby("date", sort=True).contribution.sum().nlargest(5).index)
    high = direct[["buy_pct", "sell_pct"]].max(axis=1, skipna=False).gt(1)
    assert direct[["buy_pct", "sell_pct"]].notna().all().all()
    return dict(complete=direct, unresolved=t[t.outage.gt(0)], best5=direct[five], ex5=direct[~five],
                over1=direct[high], at_most1=direct[~high])


def describe(t):
    observed = t[t.first_usd.notna()]
    n = len(observed)
    original = t.pnl.sum()
    matched = observed.pnl.sum(min_count=1)
    values = dict(trades=len(t), dates=t.date.nunique(), original_usd=original, pairs=n,
                  unmatched_usd=t.loc[t.first_usd.isna(), "pnl"].sum(), matched_usd=matched,
                  qty12=observed.enough12.sum(), qty60=observed.enough60.sum(),
                  abs_median_bp=observed.gross_delta_bp.abs().quantile(.5),
                  **{k+"_usd": observed[k+"_usd"].sum(min_count=1) for k in ALTERNATIVES})
    for lag in LAGS:
        suffix = str(lag)
        cover = t["coverage"+suffix]
        charge = "fee"+suffix
        values.update({"both"+suffix: cover.eq(2).sum(), "either"+suffix: cover.gt(0).sum(),
                       "cost"+suffix: t[charge].sum(), "fixed"+suffix: original-t[charge].sum(),
                       "paired_known"+suffix: observed["coverage"+suffix].gt(0).sum(),
                       "first_less_fee"+suffix: (observed.first_usd-observed[charge]).sum(min_count=1)})
    return values


def run(root=OUT):
    book = orders(root)
    table = book.merge(records(book), on=TRIP, validate="1:1").merge(penalties(book), on=TRIP, validate="1:1")
    assert len(book) == len(table)
    table = table.sort_values(TRIP)
    controls(table, root)
    rows = []
    for rule, pool in product(RULES, POOLS):
        t = table[table.rule.eq(rule) & table.pool.eq(pool)]
        for label, obs in subsets(t).items():
            rows.append(dict(rule=rule, pool=pool, subset=label, **describe(obs)))
    keep = TRIP+["qty", "outage", "pnl", "entry_lag", "exit_lag", "enough12", "enough60", "gross_delta_bp"]
    keep += [k+"_usd" for k in ALTERNATIVES]
    keep += [k for k in table if k.startswith(("half_", "extra_", "fee", "coverage"))]
    publish(table[keep], root/"test/turnover_trades.csv.gz", precision="%.14g")
    publish(pd.DataFrame(rows), root/"test/turnover_summary.csv", precision="%.14g")
    print("Checked", len(table), "trades across", len(RULES)*len(POOLS), "rule and pool combinations")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
