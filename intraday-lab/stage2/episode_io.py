"""Backward-only EDGAR checks for the repeated low-turnover positions.

The order universe is closed before reading the filing directory. This is
descriptive evidence, including intraday announcements from earlier days.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from inputs import CACHE, HOME
from material_io import CAL, DOC, collect, directory
from scoring import OUT, publish

FOLDER = CACHE/"episodes"
FILES = HOME/"episode_files.csv.gz"
PAGES = HOME/"episode_index.csv.gz"
COLUMNS = ["window", "date", "symbol", "cik", "qty", "pnl"]
PERIODS = ["earlier", "develop", "validate", "test", "summer", "later"]


def read(path, dates=None):
    return pd.read_csv(path, keep_default_na=False, low_memory=False, parse_dates=dates,
                       float_precision="round_trip")


def orders(root=OUT):
    a = read(root/"test/rerank_trades.csv.gz", ["date"])
    b = read(root/"test/resolution_orders.csv.gz", ["date"])
    b = b[b.window.isin(["summer", "later"]) & b.signal.eq(5) & b.execution.eq(5)]
    merged = []
    for t in (a, b):
        z = t[t.rule.eq("X.sec") & t.pool.eq("thin") & t.qty.gt(0)]
        merged.append(z[COLUMNS])
    x = pd.concat(merged, ignore_index=True).sort_values(["date", "symbol"]).reset_index(drop=True)
    assert list(x.window.unique()) == PERIODS and x.cik.gt(0).all()
    assert not x.duplicated(["cik", "date"]).any() and not x.duplicated(["symbol", "date"]).any()
    x["day"] = CAL.dates.get_indexer(x.date)
    assert x.day.ge(5).all() and CAL.full[x.day].all()
    x["since"] = CAL.dates[x.day-5]+pd.Timedelta(hours=9, minutes=15)
    x["cut"] = x.date+pd.Timedelta(hours=9, minutes=15)
    x["previous"] = CAL.dates[x.day-1]+pd.Timedelta(hours=16)
    return x


def candidates(book, filings):
    t = filings[filings.cik.isin(book.cik)]
    x = book[["date", "cik", "since"]].merge(t, on="cik", validate="m:m")
    used = x.filed.between(x.since.dt.normalize(), x.date)
    subset = x.loc[used, filings.columns].drop_duplicates()
    assert not subset.duplicated(DOC).any()
    return subset.sort_values(DOC).reset_index(drop=True)


def local(p):
    return p if p.exists() else FOLDER/p.name


def build(root=OUT, rebuild=False, download=False, supplementary=False):
    FOLDER.mkdir(parents=True, exist_ok=True)
    t = orders(root)
    if rebuild:
        choices = candidates(t, directory())
        if FILES.exists():
            pd.testing.assert_frame_equal(choices, read(FILES, ["filed"]))
        else:
            publish(choices, local(FILES))
    x = read(local(FILES), ["filed"])
    pd.testing.assert_frame_equal(candidates(t, x), x)
    print("Fixed orders", len(t), "candidate filing pages", len(x), flush=True)
    if download:
        ref = read(PAGES) if PAGES.exists() else None
        if supplementary:
            from material_io import FILINGS, FOLDER as bulk
            known = read(FILINGS if FILINGS.exists() else bulk/FILINGS.name)
            extra = x.merge(known[DOC], how="left", on=DOC, validate="1:1", indicator=True)
            data = collect(extra[extra._merge.eq("left_only")], ref)
            print("Checked", len(data), "additional pages not shared with the overnight experiment")
            return
        data = collect(x, ref)
        if ref is not None:
            pd.testing.assert_frame_equal(ref, data)
        else:
            publish(data, local(PAGES))
    if local(PAGES).exists():
        data = read(local(PAGES))
        pd.testing.assert_frame_equal(data[DOC], x[DOC])
        print("Checked", len(data), "SEC indexes,", (data.detail_et != "").sum(), "receipt times")


def annotated(book):
    filings = read(local(FILES), ["filed"])
    pd.testing.assert_frame_equal(candidates(book, filings), filings)
    pages = read(local(PAGES))
    pd.testing.assert_frame_equal(filings[DOC], pages[DOC])
    combined = filings.merge(pages, on=DOC, how="left", validate="1:1")
    combined["accepted"] = pd.to_datetime(combined.detail_et)
    combined["ok"] = (combined.exact_id.eq(1) & combined.issuer_present.eq(1)
                      & combined["items"].eq(combined.index_items) & combined.accepted.notna())
    return assign(book, combined)


def assign(book, reports):
    """Use the verified receipt time, not the timestamp in the directory."""
    joined = book[["cik", "date", "cut", "since", "previous"]].merge(reports, on="cik", validate="m:m")
    t = joined[joined.filed.between(joined.since.dt.normalize(), joined.date)]
    t = t.assign(in_range=t.ok & t.accepted.gt(t.since) & t.accepted.le(t.cut))
    keys = ["cik", "date"]
    counts = t.groupby(keys).agg(candidates=("ok", "size"), checked=("ok", "sum"),
                                  matches=("in_range", "sum"))
    last = t[t.in_range].sort_values(["accepted", "accession"], ascending=[False, True])
    chosen = last.drop_duplicates(keys).set_index(keys)[["accepted", "accession", "items"]]
    result = book.join(counts, on=keys, validate="1:1").join(chosen, on=keys, validate="1:1")
    for k in ("candidates", "checked", "matches"):
        result[k] = result[k].fillna(0).astype(int)
    uncertain = result.checked.lt(result.candidates)
    result["kind"] = np.select([uncertain, result.matches.eq(0), result.accepted.ge(result.previous)],
                               ["unknown", "none", "overnight"], default="prior")
    result.loc[uncertain, ["accession", "items"]] = ""
    result.loc[uncertain, "accepted"] = pd.NaT
    for field in ("since", "previous", "cut", "accepted"):
        result[field] = result[field].dt.strftime("%Y-%m-%d %H:%M:%S").fillna("")
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--rebuild", action="store_true", help="compare with dated SEC bulk snapshot")
    cli.add_argument("--download", action="store_true", help="recheck all possible SEC filing pages")
    cli.add_argument("--supplementary", action="store_true", help="only cache pages not already in material_files")
    build(**vars(cli.parse_args()))
