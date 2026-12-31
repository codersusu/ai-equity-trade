"""Report coincident 8-K items in the already-filled announcement sample.

Classifying form items is neither a surprise estimate nor evidence that all
price changes were caused by a release. No recalculation of portfolio sizes.
"""
import argparse
import gzip
from pathlib import Path
import re

import numpy as np
import pandas as pd

from inputs import CACHE, HOME, RAW
from notices import as_text
import release_check as detail
from scoring import OUT, publish

IDS = ["cik", "accession"]
PIN = HOME/"filing_items.csv.gz"
TYPES = ["results", "results_fd", "multiple", "unknown"]


def classify(codes):
    keys = set(codes.split("|"))
    if "2.02" not in keys:
        return "unknown"
    extra = keys-{"2.02", "9.01"}
    if not extra:
        return "results"
    if extra == {"7.01"}:
        return "results_fd"
    return "multiple"


def collect(ref, download):
    items = []
    for z in ref.itertuples():
        suffix = ".html.gz" if z.url.endswith(".html") else ".htm.gz"
        path = detail.FOLDER/f"{z.cik}-{z.accession}{suffix}"
        if not path.exists() and download:
            detail.fetch(z.cik, z.accession, z.url)
        if not path.exists() and z.detail_et:
            raise FileNotFoundError(f"{path} missing index. Use --download to confirm it.")
        info = gzip.decompress(path.read_bytes()) if path.exists() else b""
        assert z.detail_et == detail.details(info, z.cik, z.accession)["detail_et"]
        ids = re.findall(r"\bItem\s+(\d+\.\d+):", as_text(info))
        items.append("|".join(sorted(set(ids))))
    return ref[IDS].assign(index_items=items)


def headers(ref):
    x = pd.read_parquet(RAW/"announcements.parquet",
                        columns=["accession_number", "cik", "items", "form", "acceptance_source"])
    x = x[x.form.eq("8-K") & x.acceptance_source.eq("filing_header")].copy()
    x["cik"] = x.cik.astype(int)
    use = x.rename(columns={"accession_number": "accession"})
    pairs = ref.merge(use, on=IDS, how="left", validate="1:1")
    assert pairs["items"].notna().all()
    return pairs["items"].map(lambda k: "|".join(sorted(set(re.findall(r"\b\d+\.\d+\b", k)))))


def summary(t):
    out = []
    for (w, rule), group in t.groupby(["window", "rule"]):
        for label in TYPES:
            obs = group[group["class"] == label]
            out.append(dict(window=w, rule=rule, mix=label, trades=len(obs), total=len(group),
                       share_pct=100*len(obs)/len(group), days=obs.date.nunique(),
                       agree=int(obs.index_items.eq(obs.header_items).sum()),
                       checked=obs.verified.sum(), net_usd=obs.pnl.sum(),
                       contribution_bp=obs.contribution.sum()*10000, wins=obs.pnl.gt(0).sum()))
    return pd.DataFrame(out)


def run(root=OUT, rebuild=False, download=False):
    refs, transactions = [], []
    folder = root/"test"
    for batch in ["primary", "later"]:
        refs.append(pd.read_csv(HOME/f"release_{batch}_inputs.csv.gz", keep_default_na=False))
        transactions.append(pd.read_csv(folder/f"release_{batch}.csv.gz", keep_default_na=False))
    ref = pd.concat(refs, ignore_index=True)
    assert not ref.duplicated(IDS).any()
    if rebuild or download:
        observed = collect(ref, download)
        publish(observed, CACHE/PIN.name)
        if PIN.exists() and PIN.read_bytes() != (CACHE/PIN.name).read_bytes():
            raise ValueError("The SEC item sample changed")
    source = pd.read_csv(PIN if PIN.exists() else CACHE/PIN.name, keep_default_na=False)
    pd.testing.assert_frame_equal(source[IDS], ref[IDS])
    source["header_items"] = headers(ref)
    source["class"] = source.index_items.map(classify)
    assert source.header_items.map(classify).ne("unknown").all()
    joined = pd.concat(transactions, ignore_index=True).merge(source, on=IDS, how="left", validate="m:1")
    assert joined["class"].isin(TYPES).all()
    diagnostics = source[source.index_items.ne(source.header_items)]
    publish(diagnostics, folder/"item_conflicts.csv")
    publish(summary(joined), folder/"item_groups.csv", precision="%.14g")
    print("Selected filings", len(source), "item lists disagree", len(diagnostics), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--rebuild", action="store_true", help="re-read private saved SEC detail pages")
    run(**vars(cli.parse_args()))
