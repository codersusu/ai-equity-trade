"""Reconstruct the monthly ETF sample with dated identity and liquidity.

Day t eligibility never consults a contemporary list or an end-of-period
survival flag. Only the month and ordinal rank are exported, not prices or
dollar volumes. The SEC Series/Classes downloads may change over time.
"""
import argparse
from functools import lru_cache
import gzip
from hashlib import sha256
import io
from pathlib import Path
import re
import time

import numpy as np
import pandas as pd

from bars import MONTHS
from inputs import CACHE, HOME, read_url
from ledger import CAL
from midas_io import read_quarter, period_days
from pools import GROUPS
from scoring import OUT, publish
from stock_rules import day_records

FOLDER = CACHE/"series"
ROSTER = HOME/"rolling_funds.csv.gz"
PERIODS = MONTHS[1:]
CORE = set(GROUPS["core"])
FAMILIES = re.compile(r"ishares|SPDR|vanguard|Schwab|Invesco|PowerShares|Market Vectors|Van\s*Eck", re.I)
OTHER = re.compile(r"BOND|TREASUR|T-BILL|\bTIPS\b|MBS|inflation.protected|CURRENC|HEDGED|LOAN|"
                   r"FIXED.INCOME|HIGH.YIELD|CONVERTIB|PREFERRED|ULTRA|BEAR|BULL|EXCHANGE.RATE|FUTURE|"
                   r"COMMODIT|SHORT\s|MONEY\sMARKET|DEBT|BITCOIN|CASH|LEVERAG|INVERSE|CALL|OPTION|"
                   r"[0-9]x\b|SENIOR|MUNICIPAL", re.I)


def series_archive(spec, download):
    year = spec.year
    path = FOLDER/f"{year}.csv.gz"
    if path.exists():
        data = gzip.decompress(path.read_bytes())
    elif download:
        assert spec.url.startswith("https://www.sec.gov/files/investment/data/other/")
        data = read_url(spec.url, spec.bytes).getvalue()
        time.sleep(1.)
    else:
        raise FileNotFoundError(f"{path}: use --download for historical SEC Series and Class files")
    if len(data) != spec.bytes or sha256(data).hexdigest() != spec.sha256:
        raise ValueError(f"{year} series download has changed")
    if not path.exists():
        path.write_bytes(gzip.compress(data, compresslevel=3, mtime=0))
    return parse(data, year)


def parse(data, year):
    text = data.decode("utf-8-sig")
    offset, = [j for j, r in enumerate(text.splitlines()[:5]) if "ticker" in r.lower()]
    assert offset == int(year in {2015, 2017})
    table = pd.read_csv(io.StringIO(text), skiprows=offset, usecols=[1, 4, 5, 6, 8],
                        dtype=str, keep_default_na=False)
    assert [re.sub("[ _]", "", k.lower()) for k in table.columns] in [
          ["cik", "seriesid", "seriesname", "classid", "classticker"],
          ["cik", "seriesid", "seriesname", "classid", "classtickersymbol"],
          ["ciknumber", "seriesid", "seriesname", "classid", "classticker"]]
    table.columns = ["cik", "series", "title", "class_id", "symbol"]
    for column in table:
        table[column] = table[column].str.strip()
    table = table[table.symbol.str.fullmatch(r"[A-Z]{1,5}")]
    return table.assign(class_year=year)


@lru_cache(maxsize=1)
def registered(q):
    data = read_quarter(q)
    last = period_days(q)[-1]
    ref = pd.read_csv(HOME/"midas_inputs.csv").set_index("quarter")
    assert ref.at[str(q), "securities"] == "ETF|Stock"
    members = data.symbol.str.fullmatch(r"[A-Z]{1,5}") & ~data.stock & data.date.eq(last)
    ids = pd.Index(sorted(data.loc[members, "symbol"]))
    assert len(ids) and ids.is_unique
    return ids, last


def prior_month(month):
    t = MONTHS.index(month)
    j = CAL.dates.searchsorted(pd.Timestamp(month+"-01"))
    past = np.flatnonzero(CAL.full[:j])[-20:]
    assert len(past) == 20
    q = pd.Period(month, freq="M").asfreq("Q")-3
    ids, last = registered(q)
    assert last < CAL.dates[past[0]]
    history = pd.concat([day_records(m) for m in MONTHS[max(t-2, 0):t]], ignore_index=True)
    s = history[history.i.isin(past) & history.symbol.isin(ids) & history.minutes.ge(300)]
    assert not s.duplicated(["symbol", "i"]).any()
    y = s.groupby("symbol").dollars.agg(["size", "median"]).reset_index()
    out = y[y["size"].ge(16) & y["median"].ge(20e6)].sort_values(["median", "symbol"],
                                                              ascending=[False, True])
    cutoff = CAL.dates[past[-1]]
    assert cutoff < pd.Timestamp(month+"-01")
    return out.assign(month=month, class_year=int(month[:4])-1, status_date=last,
                      last_liquidity_day=cutoff, midas_etfs=len(ids))


def classify(candidates, listings):
    on = ["class_year", "symbol"]
    info = listings.copy()
    info["multiple"] = info.duplicated(on, keep=False)
    info = info.drop_duplicates(on)
    d = candidates.merge(info, on=on, how="left", validate="m:1")
    d["decision"] = np.select([
        d.symbol.isin(CORE), d.series.isna(), d.multiple.eq(True),
        ~d.title.str.contains(FAMILIES, na=False),
        d.title.str.contains(OTHER, na=False)],
        ["fixed_core", "no_series", "ambiguous", "other_series", "other_mandate"], default="eligible")
    d.loc[d.multiple.eq(True), ["cik", "series", "title", "class_id"]] = np.nan
    d = d.sort_values(["month", "median", "symbol"], ascending=[True, False, True]).reset_index(drop=True)
    ok = d.decision.eq("eligible")
    d["position"] = (d.groupby("month").decision.transform(lambda g: g.eq("eligible").cumsum())
                       .where(ok, 0).astype(int))
    assert d.loc[ok, "series"].str.fullmatch("S[0-9]{9}").all()
    assert d.loc[ok, "class_id"].str.fullmatch("C[0-9]{9}").all()
    assert not d.loc[ok].duplicated(["month", "series"]).any()
    d["cik"] = d.cik.fillna("0").astype(int)
    return d.drop(columns=["median", "multiple"])


def universe(download):
    registry = pd.read_csv(HOME/"class_inputs.csv", parse_dates=["posted"])
    assert list(registry.year) == list(range(2014, 2026))
    assert registry.posted.dt.year.eq(registry.year).all()
    FOLDER.mkdir(exist_ok=True, parents=True)
    sheets = pd.concat([series_archive(spec, download) for spec in registry.itertuples()],
                       ignore_index=True)
    history = []
    for m in PERIODS:
        history.append(prior_month(m))
        if m.endswith("-12"):
            print("ETF pool through", m, flush=True)
    data = classify(pd.concat(history, ignore_index=True), sheets)
    g = data[data.decision.eq("eligible")]
    assert data.month.nunique() == len(PERIODS)
    assert len(data) == 18536 and data.symbol.nunique() == 443
    assert not data.duplicated(["month", "symbol"]).any()
    print("Selected", len(g), "symbol-months", g.symbol.nunique(), "non-core symbols", flush=True)
    return data


def run(root=OUT, download=False):
    data = universe(download)
    path = FOLDER/ROSTER.name
    publish(data, path)
    if ROSTER.exists() and path.read_bytes() != ROSTER.read_bytes():
        raise ValueError("Historical ETF classifications changed")
    out = data.groupby("month").agg(registered=("midas_etfs", "first"), liquid=("symbol", "size"))
    for name in sorted(data.decision.unique()):
        out[name] = data.decision.eq(name).groupby(data.month).sum()
    assert out.iloc[:, 2:].sum(axis=1).eq(out.liquid).all()
    selected = data[data.decision.eq("eligible")]
    entrants = []
    previous = set()
    for month, z in selected.groupby("month", sort=True):
        tickers = set(z.symbol)
        entrants.append(dict(month=month, additions=len(tickers-previous), departures=len(previous-tickers)))
        previous = tickers
    out = out.join(pd.DataFrame(entrants).set_index("month"), validate="1:1")
    assert out.notna().all().all()
    publish(out.reset_index(), root/"test/rolling_universe.csv")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--download", action="store_true")
    run(**vars(cli.parse_args()))
