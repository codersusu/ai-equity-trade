"""Independent event-clock checks. No prices or strategies accessed.

Compare fixed EDGAR-header times to original filing detail pages. The SEC
nightly ZIP is an optional additional comparison, never a trading input.
"""
import argparse
import hashlib
import re
import time
from urllib.request import Request, urlopen

import pandas as pd

from inputs import CACHE, HOME, RAW, UA
from notices import as_text

ZONE = "America/New_York"
DEST = CACHE/"clock"


def releases():
    fields = "cik accession_number form items announced_at acceptance_source ticker ticker_confidence".split()
    data = pd.read_parquet(RAW/"announcements.parquet", columns=fields)
    mask = (data.form == "8-K") & data["items"].str.contains(r"(?:^|,)\s*2\.02\s*(?:,|$)")
    data = data.loc[mask & (data.acceptance_source == "filing_header")].copy()
    check = pd.read_parquet(RAW/"_acceptance.parquet").set_index("accession", verify_integrity=True)
    data = data.rename(columns={"accession_number": "accession", "ticker": "vendor_symbol"})
    data["local"] = data.announced_at.dt.tz_convert(ZONE).dt.tz_localize(None)
    data = data[(data.local >= "2014-12-01") & (data.local < "2026-04-01")].copy()
    assert data.announced_at.eq(data.accession.map(check.accepted_at)).all()
    assert data.accession.map(check.status).eq("ok").all()
    data["cik"] = data.cik.astype(int)
    assert not data.duplicated(["cik", "accession"]).any()
    return data


def sample(data):
    """Two per real quarter, deterministic before joining any prices."""
    unique = data.drop_duplicates("accession").copy()
    unique["quarter"] = unique.local.dt.to_period("Q")
    unique["key"] = unique.accession.map(lambda s: hashlib.sha256(s.encode()).hexdigest())
    test = unique[unique.local >= "2015-01-01"].sort_values(["quarter", "key"])
    return test.groupby("quarter").head(2)


def request_detail(row, download):
    key = row.accession.replace("-", "")
    url = f"https://www.sec.gov/Archives/edgar/data/{row.cik}/{key}/{row.accession}-index.html"
    path = DEST/(row.accession+".html")
    source = None
    if not path.exists() and download:
        for i in range(3):
            try:
                with urlopen(Request(url, headers={"User-Agent": UA}), timeout=45) as r:
                    source = r.read()
                path.write_bytes(source)
                break
            except OSError as err:
                if getattr(err, "code", 0) in (403, 404):
                    break
                time.sleep(5*2**i)
        time.sleep(.65)
    if path.exists():
        source = path.read_bytes()
    text = as_text(source) if source else ""
    hit = re.search(r"\bAccepted\s+(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", text)
    when = hit[1] if hit else ""
    return dict(cik=row.cik, accession=row.accession, reported_et=str(row.local), detail_et=when,
                equal=int(when == str(row.local)), item_202=int("Item 2.02" in text), url=url)


def clock_effect(frame):
    """What if the SEC ZIP Z-suffixed wall clocks were all treated as UTC?"""
    from ledger import CAL
    import numpy as np
    calendar = CAL.dates
    cutoff = calendar+pd.Timedelta(hours=9, minutes=15)
    closes = calendar+pd.Timedelta(hours=16)
    out = frame.copy()
    for k, stamp in [
        ("header", pd.to_datetime(frame.reported_et)),
        ("zip", pd.to_datetime(frame.sec_zip, utc=True, format="mixed").dt.tz_convert(ZONE).dt.tz_localize(None))]:
        loc = cutoff.searchsorted(stamp)
        prev = loc-1
        found = ((loc > 0) & (loc < len(calendar)) & CAL.full[prev] &
                 (stamp >= closes[prev]) & CAL.full[np.minimum(loc, len(calendar)-1)])
        out[k+"_window"] = np.where(found, calendar[np.minimum(loc, len(calendar)-1)]
                                             .strftime("%Y-%m-%d"), "")
    return out


def bulk_check(data, download=False):
    bulk = pd.read_csv(CACHE/"filings.csv.gz", keep_default_na=False,
                       usecols="cik accessionNumber filingDate acceptanceDateTime items form".split())
    bulk = bulk.loc[(bulk.form == "8-K") &
                    bulk["items"].str.contains(r"(?:^|,)\s*2\.02\s*(?:,|$)")].copy()
    bulk = bulk.rename(columns={"accessionNumber": "accession"})
    # The 2026-12-30 ZIP repeats the identical Johnson & Johnson accession
    # 0000200406-18-000049. Conflicting keys still fail the strict join.
    bulk = bulk.drop_duplicates()
    stmt = pd.read_parquet(RAW/"earnings.parquet",
                           columns=["cik", "accession_number", "statement_accepted_at", "knowledge_date"])
    stmt = stmt.rename(columns={"accession_number": "accession"})
    stmt["cik"] = stmt.cik.astype(int)
    pair = data.merge(bulk, how="left", on=["accession", "cik"], validate="1:1")
    pair = pair.merge(stmt, how="left", on=["accession", "cik"], validate="1:1")
    pair["year"] = pair.local.dt.year
    pair = pair[pair.year >= 2015].copy()
    parsed = pd.to_datetime(pair.acceptanceDateTime, utc=True, format="mixed", errors="coerce")
    pair["same_utc"] = pair.announced_at.eq(parsed)
    pair["mislabelled_et"] = pair.local.eq(parsed.dt.tz_localize(None))
    pair["other_or_missing"] = ~(pair.same_utc | pair.mislabelled_et)
    unusual = pair.loc[~pair.same_utc].copy()
    detail = []
    for r in unusual.itertuples():
        row = request_detail(r, download)
        row["sec_zip"] = r.acceptanceDateTime
        detail.append(row)
    if detail:
        out = clock_effect(pd.DataFrame(detail))
        out.to_csv(CACHE/"filing_conflicts.csv", index=False)
        print("Original pages checked", len(out), int(out.equal.sum()), flush=True)
    pair["statement"] = pair.statement_accepted_at.notna()
    pair["later"] = pair.statement_accepted_at > pair.announced_at
    pair["knowledge_equals_header"] = pair.statement & pair.knowledge_date.eq(pair.announced_at)
    pair["statement_lag_hours"] = (pair.statement_accepted_at-pair.announced_at).dt.total_seconds()/3600
    return pair.groupby("year").agg(releases=("cik", "size"), issuers=("cik", "nunique"),
        same_utc=("same_utc", "sum"), mislabelled_et=("mislabelled_et", "sum"),
        other_or_missing=("other_or_missing", "sum"), statement=("statement", "sum"),
        later=("later", "sum"), knowledge_equals_header=("knowledge_equals_header", "sum"),
        median_hours=("statement_lag_hours", "median")).reset_index()


def main(download=False, bulk=False):
    data = releases()
    DEST.mkdir(parents=True, exist_ok=True)
    rows = []
    for r in sample(data).itertuples():
        rows.append(request_detail(r, download))
        if len(rows) % 10 == 0:
            print(len(rows), sum(t["equal"] for t in rows), flush=True)
    result = pd.DataFrame(rows)
    result.to_csv(CACHE/"filing_sample.csv", index=False)
    if (HOME/"filing_sample.csv").exists() and download:
        pinned = pd.read_csv(HOME/"filing_sample.csv", keep_default_na=False)
        pd.testing.assert_frame_equal(pinned, result)
    if bulk:
        out = bulk_check(data, download)
        out.to_csv(CACHE/"bulk_comparison.csv", index=False, float_format="%.4f")
        print(out.sum(numeric_only=True))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--bulk", action="store_true")
    main(**vars(cli.parse_args()))
