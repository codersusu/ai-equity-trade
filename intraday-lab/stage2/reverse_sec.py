"""Reverse lookup, starting from the SEC bulk universe, not from vendor rows.

The bulk snapshot changes daily and cannot be required for reproduction of
the frozen strategy. Recovered events are documented for sensitivity only.
"""
import argparse
from pathlib import Path

import pandas as pd

from clock_audit import ZONE, releases, request_detail
from inputs import CACHE, RAW
from issuers import links_from_files
from scoring import publish


def compare(download=False):
    x = releases()
    cols = ["cik", "accessionNumber", "filingDate", "form", "items", "acceptanceDateTime"]
    sec = pd.read_csv(CACHE/"filings.csv.gz", keep_default_na=False, usecols=cols)
    sec = sec.rename(columns={"accessionNumber": "accession"})
    # Use filing date on the left. Three accepted in March have April filing dates.
    z = sec[(sec.form == "8-K") & sec["items"].str.contains(r"(?:^|,)\s*2\.02\s*(?:,|$)") &
            sec.filingDate.between("2015-01-01", "2026-03-31")].drop_duplicates()
    left = z.merge(x[["cik", "accession", "local"]], on=["cik", "accession"], how="left", validate="1:1")
    identities = links_from_files("2026-03-31")
    left["missing"] = left.local.isna()
    left["ever_mapped"] = left.cik.isin(identities.cik)
    left["unseen_with_link"] = left.missing & left.ever_mapped
    totals = left.groupby(left.filingDate.str[:4]).agg(sec_item_202=("cik", "size"),
        in_feed=("local", "count"), missing=("missing", "sum"), ever_link=("ever_mapped", "sum"),
        missing_with_link=("unseen_with_link", "sum")).reset_index(names="filing_year")
    bad = left[left.missing].copy()
    unlinked = bad.groupby("cik").agg(count=("form", "size"), first=("filingDate", "min"),
        last=("filingDate", "max"), any_symbol_link=("ever_mapped", "any")).reset_index()
    include = bad[bad.ever_mapped].copy()
    check = pd.read_parquet(RAW/"_acceptance.parquet").set_index("accession")
    include["local"] = pd.to_datetime(include.acceptanceDateTime, utc=True, format="mixed").dt.tz_convert(
        ZONE).dt.tz_localize(None)
    detail = []
    for r in include.itertuples():
        row = request_detail(r, download)
        row["vendor_status"] = check.status.get(r.accession, "absent")
        detail.append(row)
    return totals, unlinked, pd.DataFrame(detail)


def run(folder, download=False):
    totals, gaps, details = compare(download=download)
    print(totals.sum(numeric_only=True), flush=True)
    print("Caution: any symbol link here uses all available dates. This is diagnostic only.")
    print(details[["cik", "detail_et", "equal", "item_202", "vendor_status"]].to_string(index=False))
    for name, result in zip(["reverse_filing_counts", "reverse_issuers", "recovered"],
                            [totals, gaps, details], strict=True):
        publish(result, folder/(name+".csv"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="folder", type=Path, default=CACHE)
    cli.add_argument("--download", action="store_true")
    run(**vars(cli.parse_args()))
