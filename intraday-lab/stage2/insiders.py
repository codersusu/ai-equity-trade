"""Read SEC Form 3/4/5 quarters in memory. Persist no names or addresses.

Issuer links use only filing dates and issuer CIK/ticker, never a current
ticker map. Purchases are a secondary public-information event, not advice
or a claim about a filer's motive. Code P can include private transactions.
"""
import argparse
import csv
import gzip
import hashlib
import io
from pathlib import Path
import time
from urllib.request import Request, urlopen
import zipfile

import pandas as pd

from acquire_sec import CACHE, HOME, UA

BASE = "https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/"
QTRS = [str(x).lower() for x in pd.period_range("2013Q4", "2026Q1", freq="Q")]
DEST = CACHE/"inside"


def fetch(q, local=None):
    url = BASE+q+"_form345.zip"
    if local and (local/(q+"_form345.zip")).exists():
        body = (local/(q+"_form345.zip")).read_bytes()
    else:
        for i in range(5):
            try:
                request = Request(url, headers={"User-Agent": UA})
                with urlopen(request, timeout=165) as r:
                    body = r.read()
                    if not zipfile.is_zipfile(io.BytesIO(body)):
                        raise IOError("Truncated or non-ZIP SEC response")
                break
            except OSError as err:
                print(q, err, flush=True)
                if i == 4:
                    raise
                time.sleep(8*2**i)
    digest = hashlib.sha256(body).hexdigest()
    pin = HOME/"insider_inputs.csv"
    if pin.exists():
        target = pd.read_csv(pin).set_index("quarter").loc[q]
        if target.sha256 != digest or target.url != url:
            raise ValueError(f"{q} changed. Acquire archived input or create a new study.")
    return body, [q, url, len(body), digest]


def table(arc, key, fields):
    source = next(x for x in arc.namelist() if x.upper().split("/")[-1] == key+".TSV")
    names = ["ACCESSION_NUMBER"]+fields.split()
    data = pd.read_csv(arc.open(source), sep="\t", usecols=names, quoting=csv.QUOTE_NONE,
                       encoding_errors="replace", keep_default_na=False, dtype=str)
    return data[names].set_index("ACCESSION_NUMBER")


def clean_date(s):
    return pd.to_datetime(s, format="%d-%b-%Y", errors="coerce")


def extract(arc):
    sub = table(arc, "SUBMISSION", "FILING_DATE DOCUMENT_TYPE ISSUERCIK ISSUERTRADINGSYMBOL")
    sub.columns = ["date", "form", "cik", "ticker"]
    sub = sub[sub.form.isin(["3", "4", "5"])].copy()
    sub["ticker"] = sub.ticker.str.strip().str.upper()
    sub["date"] = clean_date(sub.date)
    sub["cik"] = pd.to_numeric(sub.cik, errors="coerce")
    ns = len(sub)
    sub = sub[sub.ticker.str.fullmatch(r"[A-Z]{1,5}") & sub.date.notna() &
              (sub.cik > 0) & ~sub.ticker.isin(["NONE", "NULL"])].copy()
    sub["cik"] = sub.cik.astype(int)
    # A joint submission is not multiple independent votes. Ignore such
    # documents for the purchase signal but retain their issuer links.
    owners = table(arc, "REPORTINGOWNER", "RPTOWNERCIK RPTOWNER_RELATIONSHIP")
    owners = owners[~owners.index.duplicated(keep=False) &
                    owners.RPTOWNER_RELATIONSHIP.str.contains(r"Director|Officer", case=False)]
    form4 = sub[(sub.form == "4") & sub.index.isin(owners.index)]
    legs = table(arc, "NONDERIV_TRANS", "SECURITY_TITLE TRANS_DATE TRANS_CODE EQUITY_SWAP_INVOLVED "
                 "TRANS_SHARES TRANS_PRICEPERSHARE TRANS_ACQUIRED_DISP_CD DIRECT_INDIRECT_OWNERSHIP")
    keep = (legs.TRANS_CODE == "P") & (legs.TRANS_ACQUIRED_DISP_CD == "A") & (
        legs.DIRECT_INDIRECT_OWNERSHIP == "D") & (legs.EQUITY_SWAP_INVOLVED != "1")
    keep &= legs.SECURITY_TITLE.str.contains(r"common|ordinary", case=False)
    keep &= ~legs.SECURITY_TITLE.str.contains(r"preferred|warrant|option|convertible", case=False)
    purchases = legs.loc[keep].join(form4, how="inner")
    age = (purchases.date-clean_date(purchases.TRANS_DATE)).dt.days
    price = pd.to_numeric(purchases.TRANS_PRICEPERSHARE, errors="coerce")
    shares = pd.to_numeric(purchases.TRANS_SHARES, errors="coerce")
    purchases["usd"] = price*shares
    purchases = purchases[(price > 0) & (shares > 0) & age.between(0, 7)]
    dollars = purchases.groupby(level=0).usd.sum()
    result = form4.join(dollars, how="inner").drop(columns=["form"])
    result["usd"] = result.usd.round(2)
    if sub.index.has_duplicates:
        raise ValueError("Repeated issuer accession")
    links = sub.reset_index().sort_values(["date", "cik", "ticker", "ACCESSION_NUMBER"])
    links = links.drop_duplicates(["date", "cik", "ticker"])
    return links.drop(columns=["form"]), result.reset_index(), [ns, len(sub)]


def write_csv(df, path):
    with open(path, "wb") as file, gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as stream:
        df.to_csv(stream, index=False, lineterminator="\n")


def download(q, local):
    body, row = fetch(q, local)
    with zipfile.ZipFile(io.BytesIO(body)) as arc:
        links, purchases, counts = extract(arc)
    for name, panel in [("links", links), ("purchases", purchases)]:
        write_csv(panel, DEST/f"{q}-{name}.csv.gz")
    info = pd.DataFrame([row+counts+[len(links), len(purchases)]],
                        columns="quarter url bytes sha256 submissions with_symbol links buys".split())
    info.to_csv(DEST/f"{q}.csv", index=False)
    print(q, counts, len(links), len(purchases), flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--local", type=Path)
    ap.add_argument("--quarters", nargs="*", default=QTRS, choices=QTRS)
    args = ap.parse_args()
    DEST.mkdir(parents=True, exist_ok=True)
    for q in args.quarters:
        if not (DEST/f"{q}.csv").exists():
            download(q, args.local)
            time.sleep(.6)
    if all((DEST/f"{q}.csv").exists() for q in QTRS):
        pd.concat([pd.read_csv(DEST/f"{q}.csv") for q in QTRS]).to_csv(
            CACHE/"insider_inputs.csv", index=False)
