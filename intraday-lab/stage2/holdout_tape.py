"""Whole-holdout paired transaction marks on four facilities.

All comparisons retain the original filled share counts. Positive short
sale reports are evidence of prints only; unmatched P&L stays visible.
No price level or identifying account information is published.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import holdout_tape_io as archive
from inputs import HOME, sha
from ledger import ETF_CLASS, PrintPair, costs
from scoring import OUT, publish
import venue_data as tape
from venue_check import KEYS, assemble, lookup

TRIP = ["rule", "date", "symbol"]
ALTERNATIVES = ["first", "last", "late_entry", "late_exit", "stress"]


def month(source, folder, expected):
    assert len(source) == 7 and set(source.center) == set("NBQD")
    items = []
    for r in source.itertuples():
        path, meta = tape.locations(r.file, folder)
        assert sha(path) == r.panel_sha256
        pd.testing.assert_frame_equal(pd.read_csv(meta), source[source.file.eq(r.file)].reset_index(drop=True))
        x = pd.read_parquet(path)
        assert len(x) == r.minutes and not x.duplicated(KEYS).any()
        if len(x):
            assert x.date.dt.to_period("M").eq(pd.Period(expected)).all()
        x["center"] = r.center
        items.append(x)
    n = [z for z in items if len(z) and z.center.iat[0] == "N"]
    return lookup(assemble(n)), lookup(assemble(items))


def details(order, data):
    k = (order.date, order.symbol)
    a, b = data.get((*k, order.entry_min)), data.get((*k, order.mark))
    pair = a is not None and b is not None
    d = dict(entry_lag=a.wait if a is not None else np.nan, exit_lag=b.wait if b is not None else np.nan,
             enough12=int(pair and min(a.volume12, b.volume12) >= order.qty),
             enough60=int(pair and min(a.volume, b.volume) >= order.qty),
             entry_venues=a.venues if a is not None else 0, exit_venues=b.venues if b is not None else 0,
             gross_delta_bp=1e4*(b.first/a.first-1)-order.gross_bp if pair else np.nan)
    for name in ALTERNATIVES:
        d[name+"_usd"] = np.nan
        if pair:
            buy = a.last if name in ("last", "late_entry") else a.first
            sell = b.last if name in ("last", "late_exit") else b.first
            marks = PrintPair(buy, a.volume, sell, b.volume, order.mark)
            debit, credit, _ = costs(order.qty, marks, "stress" if name == "stress" else "base",
                                     ETF_CLASS.get(order.symbol, "stock"))
            d[name+"_usd"] = credit-debit
    return d


def compare(book, single, joint):
    rows = []
    for o in book.itertuples():
        part = details(o, single)
        all_venues = details(o, joint)
        primary_match = np.isfinite(part["first_usd"])
        if primary_match:
            assert np.isfinite(all_venues["first_usd"])
            for field in ("entry_lag", "exit_lag"):
                assert all_venues[field] <= part[field]
            for field in ("enough12", "enough60"):
                assert all_venues[field] >= part[field]
        rows.append(dict(rule=o.rule, date=o.date, symbol=o.symbol, qty=o.qty, outage=o.outage,
           original_usd=o.pnl, original_contribution=o.contribution, single_pair=int(primary_match),
           single_entry=part["entry_lag"], single_exit=part["exit_lag"], single_usd=part["first_usd"],
           single_qty12=part["enough12"], single_qty60=part["enough60"], **all_venues))
    return pd.DataFrame(rows)


def corroborate(results, ref):
    """Do not silently re-label a different set of matched observations."""
    both = results[results.outage.eq(0)].merge(ref, on=TRIP, validate="1:1", suffixes=("", "_trf"))
    assert len(both) == results.outage.eq(0).sum()
    for col, field in [("single_entry", "entry_lag_trf"), ("single_exit", "exit_lag_trf"),
                       ("single_usd", "replaces_usd"), ("single_qty12", "enough12_trf"),
                       ("single_qty60", "enough60_trf")]:
        np.testing.assert_allclose(both[col], both[field], atol=1e-5, rtol=2e-8, equal_nan=True)


def summarize(t):
    out = []
    for name, book in t.groupby("rule"):
        g = book[book.outage.eq(0)]
        values = book.groupby("date").original_contribution.sum()
        for label, obs in [
            ("complete_exits", g), ("unconfirmed", book[book.outage.eq(1)]),
            ("single_pair", g[g.single_pair.eq(1)]), ("added", g[g.single_pair.eq(0) & g.first_usd.notna()]),
            ("best5", book[book.date.isin(values.nlargest(5).index)]),
            ("worst5", book[book.date.isin(values.nsmallest(5).index)])]:
            a = obs[obs.first_usd.notna()]
            missed = obs[obs.first_usd.isna()]
            out.append(dict(rule=name, subset=label, trades=len(obs), days=obs.date.nunique(),
                    outages=int(obs.outage.sum()), matched=len(a), unmatched=len(missed),
                    original_usd=obs.original_usd.sum(), unmatched_usd=missed.original_usd.sum(),
                    matched_usd=a.original_usd.sum(min_count=1), n_pairs=obs.single_pair.sum(),
                    n_usd=obs.single_usd.sum(min_count=1),
                    **{col+"_usd": a[col+"_usd"].sum(min_count=1) for col in ALTERNATIVES},
                    prompt=int((a.entry_lag.lt(12) & a.exit_lag.lt(12)).sum()),
                    enough12=a.enough12.sum(), enough60=a.enough60.sum(),
                    median_in=a.entry_lag.quantile(.5), median_out=a.exit_lag.quantile(.5),
                    median_absolute_bp=a.gross_delta_bp.abs().quantile(.5),
                    p90_absolute_bp=a.gross_delta_bp.abs().quantile(.9),
                    over_50bp=a.gross_delta_bp.abs().gt(50).sum()))
    return pd.DataFrame(out)


def run(root=OUT):
    year_sets = [(archive.PIN, archive.FOLDER), (tape.PIN, tape.FOLDER)]
    book = archive.orders(root)
    dest = root/"test"
    parts = []
    for pin, folder in year_sets:
        manifest = pd.read_csv(pin)
        for period, group in manifest[manifest.month.le("2026-03")].groupby("month", sort=True):
            n, joined = month(group, folder, period)
            parts.append(compare(book[book.month.eq(period)], n, joined))
    t = pd.concat(parts, ignore_index=True).sort_values(TRIP)
    assert len(t) == len(book) and not t.duplicated(TRIP).any()
    corroborate(t, pd.read_csv(dest/"trf_same.csv.gz", parse_dates=["date"], keep_default_na=False, na_values=[""]))
    publish(t, dest/"four_trips.csv.gz", precision="%.14g")
    publish(summarize(t), dest/"four_summary.csv", precision="%.14g")
    print("Covered", len(t), "trips in", len(parts), "months", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    run(**vars(cli.parse_args()))
