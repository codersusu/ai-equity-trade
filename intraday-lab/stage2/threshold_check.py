"""Form 4 cent rounding: re-extract filings around the $100k boundary.

Diagnoses only the pre-specified +/- $100 band. It cannot certify values
outside this band, account for subsequent amendments, or cover missing forms.
"""
import argparse
from decimal import Decimal
import json
import time
from urllib.request import Request, urlopen

import pandas as pd

from document_check import PERIODS, form4
from inputs import CACHE, HOME, UA
import insiders
from scoring import publish

STORE = CACHE/"cutoff"
OUTPUT = "form4_cutoff.csv"


def records():
    purchases = pd.concat([pd.read_csv(insiders.DEST/f"{q}-purchases.csv.gz", keep_default_na=False,
                                       dtype={"usd": str}) for q in PERIODS], ignore_index=True)
    near = purchases[pd.to_numeric(purchases.usd).between(99900., 100100.)].copy()
    assert near.ACCESSION_NUMBER.is_unique
    return near.rename(columns={"ACCESSION_NUMBER": "accession"}).sort_values(["date", "accession"])


def extract(r, download):
    path = STORE/(r.accession+".json")
    url = f"https://www.sec.gov/Archives/edgar/data/{r.cik}/{r.accession.replace('-', '')}/{r.accession}.txt"
    if path.exists():
        return json.loads(path.read_text())
    if not download:
        raise FileNotFoundError(path)
    bulk = Decimal(r.usd)
    row = dict(accession=r.accession, date=r.date, cik=r.cik, url=url, bulk_usd=r.usd,
               bulk_include=int(bulk >= 100000))
    for j in range(3):
        try:
            with urlopen(Request(url, headers={"User-Agent": UA}), timeout=90) as f:
                text = f.read()
            value, rounded, issuer, dated = form4(text, r, rounding=True)
            row.update(status="ok", xml_usd=str(value), xml_include=int(value >= 100000),
                       issuer_flag_ok=int(issuer), date_ok=int(dated), cent_price_usd=str(rounded),
                       cents_explain=int(abs(rounded-bulk) < Decimal(".011")))
            break
        except OSError as err:
            row["status"] = f"http_{getattr(err, 'code', 0)}"
            if getattr(err, "code", 0) in (403, 404):
                break
            time.sleep(5*2**j)
    path.write_text(json.dumps(row))
    time.sleep(.85)
    return row


def run(download):
    STORE.mkdir(exist_ok=True, parents=True)
    rows = []
    for r in records().itertuples():
        row = extract(r, download)
        rows.append(row)
        if len(rows) % 50 == 0:
            print(len(rows), sum(t["status"] == "ok" for t in rows), flush=True)
        if len(rows) >= 3 and all(t["status"] == "http_403" for t in rows[-3:]):
            raise ValueError("Access restricted; stop")
    data = pd.DataFrame(rows)
    print("statuses", data.status.value_counts().to_dict(), flush=True)
    print(pd.crosstab(data.bulk_include, data.xml_include, dropna=False), flush=True)
    print(data[["issuer_flag_ok", "date_ok", "cents_explain"]].sum())
    publish(data, CACHE/OUTPUT)
    snapshot = HOME/"results"/OUTPUT
    if snapshot.exists():
        pd.testing.assert_frame_equal(pd.read_csv(snapshot), pd.read_csv(CACHE/OUTPUT))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--download", action="store_true")
    run(**vars(cli.parse_args()))
