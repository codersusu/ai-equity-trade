"""As-filed quarterly SEC financial statement facts. No consensus data.

Only first-published 10-Q reports enter the EPS signal. Require two
year-separated single-quarter GAAP observations on the SAME document.
Retain issuer/date/sector metadata for 10-K and 10-Q eligibility.
"""
import argparse
import csv
import hashlib
import io
import time
import zipfile

import numpy as np
import pandas as pd

from inputs import CACHE, HOME, read_url
from insiders import write_csv

QTRS = [str(x).lower() for x in pd.period_range("2012Q1", "2026Q1", freq="Q")]
DEST = CACHE/"statements"
BASE = "https://www.sec.gov/files/dera/data/financial-statement-data-sets/"
TAG = b"\tEarningsPerShareDiluted\tus-gaap/"


def extract(arc):
    sub = pd.read_csv(arc.open("sub.txt"), sep="\t", encoding_errors="replace",
                      usecols="adsh cik sic form period fp filed accepted instance".split(),
                      quoting=csv.QUOTE_NONE, dtype=str, keep_default_na=False)
    sub = sub[sub.form.isin(["10-Q", "10-K"])].copy()
    sub["prefix"] = sub.pop("instance").str.extract(r"^([A-Za-z]{1,5})[-_]\d{8}", expand=False).str.upper()
    if not sub.adsh.is_unique:
        raise ValueError("Multiple issuer records per accession")
    # Read in bounded chunks and retain only the single EPS concept.
    rows = []
    with arc.open("num.txt") as stream:
        header = stream.readline()
        carry = b""
        while part := stream.read(8*1024**2):
            data = carry+part
            block, delim, carry = data.rpartition(b"\n")
            if not delim:
                continue
            rows.extend(line for line in block.split(b"\n") if TAG in line)
        if TAG in carry:
            rows.append(carry)
    nums = pd.read_csv(io.BytesIO(header+b"\n".join(rows)), sep="\t", quoting=csv.QUOTE_NONE,
                       encoding_errors="replace", keep_default_na=False, dtype=str)
    keep = ((nums.qtrs == "1") & (nums.uom == "USD") & (nums.coreg == "") &
            (nums.segments == "") & (nums.tag == "EarningsPerShareDiluted"))
    nums = nums.loc[keep, ["adsh", "ddate", "value"]].drop_duplicates()
    nums["value"] = pd.to_numeric(nums.value, errors="coerce")
    nums = nums[np.isfinite(nums.value)]
    sub = sub.rename(columns={"adsh": "accession"})
    reports = sub[sub.form.eq("10-Q") & sub.fp.isin(["Q1", "Q2", "Q3"])]
    eps = nums.join(reports.set_index("accession").period, on="adsh", how="inner")
    gap = (pd.to_datetime(eps.period, format="%Y%m%d", errors="coerce")-
           pd.to_datetime(eps.ddate, format="%Y%m%d", errors="coerce")).dt.days
    def unique(mask):
        obs = eps.loc[mask, ["adsh", "value"]]
        return obs.loc[~obs.adsh.duplicated(keep=False)].set_index("adsh").value
    sub["current"] = sub.accession.map(unique(gap == 0))
    sub["year_ago"] = sub.accession.map(unique(gap.between(350, 380)))
    return sub.sort_values(["filed", "cik", "accession"])


def download(q):
    url = BASE+q+".zip"
    body = read_url(url)
    digest = hashlib.sha256(body.getbuffer()).hexdigest()
    pin = HOME/"financial_inputs.csv"
    if pin.exists():
        target = pd.read_csv(pin).set_index("quarter").loc[q]
        if target.sha256 != digest or target.url != url:
            raise ValueError(f"{q} changed. Acquire archived input or create a new study.")
    with zipfile.ZipFile(body) as arc:
        data = extract(arc)
    fields = ["quarter", "url", "bytes", "sha256", "reports", "with_pair"]
    pair = data[["current", "year_ago"]].notna().all(axis=1)
    write_csv(data, DEST/f"{q}-data.csv.gz")
    row = [q, url, body.getbuffer().nbytes, digest, len(data), int(pair.sum())]
    pd.DataFrame([row], columns=fields).to_csv(DEST/f"{q}.csv", index=False)
    print(q, row[2], row[4:], flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--quarters", nargs="*", default=QTRS, choices=QTRS)
    args = ap.parse_args()
    DEST.mkdir(parents=True, exist_ok=True)
    for q in args.quarters:
        if not (DEST/f"{q}.csv").exists():
            download(q)
            time.sleep(.8)
    if all((DEST/f"{q}.csv").exists() for q in QTRS):
        pd.concat([pd.read_csv(DEST/f"{q}.csv") for q in QTRS]).to_csv(
            CACHE/"financial_inputs.csv", index=False)
