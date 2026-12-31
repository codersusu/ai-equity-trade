"""Reduce SEC MIDAS files to a historical classification panel only.

No market data are redistributed. Only the ticker, date, Stock flag and
market-cap rank are retained locally. A rank of -1 means missing. Avoid
inferring that disappearance of a ticker proves delisting of an issuer.
"""
import argparse
import hashlib
import io
import time
import zipfile

import pandas as pd

from inputs import CACHE, HOME, read_url, sha
from market import sessions

QUARTERS = pd.period_range("2014Q2", "2026Q3", freq="Q")
PIN = HOME/"midas_inputs.csv"
FOLDER = CACHE/"midas"
CAL = sessions("2014-04-01", "2026-09-30")
KEYS = ["Date", "Ticker", "Security", "McapRank"]


def url(q):
    # The SEC catalog links this one quarter under a different directory.
    if q == pd.Period("2019Q4"):
        return "https://www.sec.gov/files/node/add/data_distribution/individual_security_2019_q4.zip"
    return ("https://www.sec.gov/files/opa/data/market-structure/metrics-individual-security/"
            f"individual_security_{q.year}_q{q.quarter}.zip")


def period_days(q):
    return CAL.dates[CAL.dates.to_period("Q") == q]


def reduce_file(data, q):
    # The SEC file for 2014Q2 is a ZIP containing another ZIP.
    with zipfile.ZipFile(data) as outer:
        inner = [f for f in outer.namelist() if f.lower().endswith(".zip")]
        if inner:
            if len(inner) != 1 or outer.getinfo(inner[0]).file_size > 64*1024**2:
                raise ValueError(f"{q} unexpected wrapper")
            data = io.BytesIO(outer.read(inner[0]))
    with zipfile.ZipFile(data) as arc:
        files = [r for r in arc.namelist() if r.lower().endswith(".csv")
                 and not r.startswith("__MACOSX/")]
        if len(files) != 1:
            raise ValueError(f"{q} unexpected file list {files}")
        with arc.open(files[0]) as src:
            f = pd.read_csv(src, usecols=KEYS, dtype=str, keep_default_na=False)
    n = len(f)
    f = f.rename(columns={"Date": "date", "Security": "security", "Ticker": "symbol"})
    # Some vintages use a decimal representation such as 20160104.0.
    stamp = f.date.str.strip().str.replace(r"\.0+$", "", regex=True)
    if not stamp.str.fullmatch(r"[0-9]{8}").all():
        raise ValueError(f"{q} unexpected dates: {stamp[~stamp.str.fullmatch(r'[0-9]{8}')].unique()[:5]}")
    f["date"] = pd.to_datetime(stamp, format="%Y%m%d")
    days = period_days(q)
    if not f.date.isin(days).all():
        raise ValueError(f"unrecognized {q} sessions: {f.loc[~f.date.isin(days), 'date'].unique()}")
    if days[-1] not in f.date.values:
        raise ValueError(f"{q}: absent quarter-end")
    f["symbol"] = f.symbol.str.strip()
    f["security"] = f.security.str.strip()
    f = f.drop_duplicates()
    exact = n-len(f)
    dupe = f.duplicated(["date", "symbol"], keep=False)
    count_dup = int(dupe.sum())
    blank = int(f.symbol.eq("").sum())
    f = f.loc[~dupe & f.symbol.ne("")].copy()
    f["stock"] = f.security.eq("Stock")
    rank = pd.to_numeric(f.McapRank, errors="coerce")
    valid = rank.between(1, 10) & rank.eq(rank.round())
    f["cap_rank"] = rank.where(valid, -1).astype("int8")
    use = f.loc[f.date.eq(days[-1]) & f.stock]
    stats = dict(rows=n, retained=len(f), dates=f.date.nunique(), expected_dates=len(days),
                 exact_duplicates=exact, conflicted_rows=count_dup, blank=blank,
                 stocks=int(f.stock.sum()), securities="|".join(sorted(f.security.unique())),
                 missing_rank=int((f.stock & ~valid).sum()), last=str(days[-1].date()),
                 stocks_last=len(use), usable_last=use.symbol.str.fullmatch(r"[A-Z]{1,5}").sum())
    assert len(use) > 1000 and not use.symbol.duplicated().any()
    f = f[["date", "symbol", "stock", "cap_rank"]].sort_values(["date", "symbol"])
    return f.reset_index(drop=True), stats


def archive(q, download):
    path = FOLDER/f"{q}.parquet"
    mark = FOLDER/f"{q}.csv"
    if mark.exists() and path.exists():
        row = pd.read_csv(mark)
        if len(row) != 1 or row.at[0, "quarter"] != str(q) or row.at[0, "url"] != url(q):
            raise ValueError(f"{q} cache identity changed")
        if row.at[0, "panel_sha256"] != sha(path):
            raise ValueError(f"{q} damaged local panel")
        return row
    if not download:
        raise FileNotFoundError(path)
    body = read_url(url(q))
    digest = hashlib.sha256(body.getbuffer()).hexdigest()
    if PIN.exists() and pd.read_csv(PIN).set_index("quarter").loc[str(q), "sha256"] != digest:
        raise ValueError(f"{q} public archive changed")
    panel, counts = reduce_file(body, q)
    panel.to_parquet(path, compression="zstd", index=False)
    result = pd.DataFrame([dict(quarter=str(q), url=url(q), bytes=body.getbuffer().nbytes, sha256=digest,
                                **counts, panel_sha256=sha(path))])
    result.to_csv(mark, index=False)
    print(q, len(panel), counts["securities"], counts["usable_last"], counts["conflicted_rows"],
          counts["dates"], counts["expected_dates"], counts["missing_rank"], flush=True)
    time.sleep(1.)
    return result


def read_quarter(q):
    if q not in QUARTERS:
        raise ValueError(q)
    return pd.read_parquet(FOLDER/f"{q}.parquet")


def last_names(q):
    data = read_quarter(q)
    cutoff = period_days(q)[-1]
    eligible = data.date.eq(cutoff) & data.stock & data.symbol.str.fullmatch(r"[A-Z]{1,5}")
    return pd.Index(sorted(data.loc[eligible, "symbol"])), cutoff


def prepare(download=False):
    FOLDER.mkdir(parents=True, exist_ok=True)
    ref = pd.concat([archive(q, download) for q in QUARTERS], ignore_index=True)
    if PIN.exists():
        pd.testing.assert_frame_equal(pd.read_csv(PIN), ref)
    else:
        ref.to_csv(CACHE/PIN.name, index=False)
    print(len(ref), "quarterly archives checked", int(ref.retained.sum()), "symbol-days")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    prepare(**vars(cli.parse_args()))
