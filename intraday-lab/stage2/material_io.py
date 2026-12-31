"""Classify non-earnings releases on all previously published X.sec candidates.

Bulk UTC times are diagnostics only. A filing can enable a trade only
after verifying local Accepted, item numbers, CIK and accession directly.
A 2.02 shown in either the original data or the SEC index vetoes an order.
"""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import re

import numpy as np
import pandas as pd

import earlier
from inputs import HOME
from issuers import Identity, links_from_files, reports_from_files
import later
from market import sessions
from material_bulk import FOLDER, PIN
from notices import as_text
import release_check as detail
from scoring import OUT, publish

CAL = sessions("2011-12-01", "2026-12-30")
KEY = ["date", "symbol"]
DOC = ["cik", "accession"]
DAYS = ["date", "cik"]
FILINGS = HOME/"material_files.csv.gz"
PAGES = HOME/"material_index.csv.gz"


def stock_days(root):
    """No returns, fills, quarterly data ahead of schedule or ex-post ticker map."""
    t = pd.read_csv(root/"test/capacity_candidates.csv.gz", parse_dates=["date"], keep_default_na=False)
    t = t[t.rule.eq("X.sec") & t.band.ne("unknown")].drop(columns="rule").reset_index(drop=True)
    t["i"] = CAL.dates.get_indexer(t.date)
    assert t.i.gt(0).all() and CAL.full[t.i].all() and not t.duplicated(KEY).any()
    t["previous"] = CAL.dates[t.i.to_numpy()-1]
    t["previous_full"] = CAL.full[t.i.to_numpy()-1]
    t["cik"], t["sic"] = 0, 0
    vintage = np.select([t.window.eq("earlier"), t.window.eq("summer"),
                         t.window.eq("later") & t.date.lt(later.SWITCH), t.window.eq("later")],
                        ["old", "2026q1", "2026q2", "2026q3"], default="main")
    for label, x in t.groupby(vintage):
        if label == "old":
            ref = Identity(earlier.links("2014-12-31"), earlier.filings("2014-12-31"))
        elif label == "main":
            ref = Identity(links_from_files("2026-03-31"), reports_from_files("2026-03-31"))
        else:
            ref = later.book(label)
        sid = ref.symbols.get_indexer(x.symbol)+1
        day = x.date.to_numpy("datetime64[D]").astype("i8")
        cik, sector = ref.resolve(sid, day)
        assert np.all((cik > 0) & (sector > 0))
        t.loc[x.index, "cik"] = cik
        t.loc[x.index, "sic"] = sector
    assert t.cik.gt(0).all() and not t.duplicated(DAYS).any()
    reports = earlier.announcements(CAL)[["i", *DOC]]
    t = t.merge(reports.rename(columns={"accession": "results"}), on=["i", "cik"],
                how="left", validate="1:1", sort=False)
    return t.sort_values(["date", "position"]).reset_index(drop=True)


def directory():
    meta = PIN if PIN.exists() else FOLDER/PIN.name
    path = FOLDER/"filings.csv.gz"
    with gzip.open(path, "rb") as stream:
        assert hashlib.file_digest(stream, "sha256").hexdigest() == json.loads(meta.read_text())[
            "filings_uncompressed_sha256"]
    t = pd.read_csv(path, keep_default_na=False, low_memory=False,
        usecols=["cik", "accessionNumber", "filingDate", "acceptanceDateTime", "form", "items"])
    assert len(t) == json.loads(meta.read_text())["filing_rows"]
    return relevant(t)


def relevant(t):
    t = t[t.form.eq("8-K")].drop(columns="form").copy()
    t["items"] = t["items"].str.replace(r"\s+", "", regex=True)
    t = t[t["items"].str.contains(r"(?:^|,)(?:2\.02|7\.01|8\.01)(?:,|$)")].copy()
    t = t.rename(columns={"accessionNumber": "accession", "filingDate": "filed",
                          "acceptanceDateTime": "bulk_utc"})
    # Older SEC history partitions can repeat the entire same record.
    # Never choose arbitrarily between conflicting facts for one filing.
    before = len(t)
    t = t.drop_duplicates().copy()
    print("Exact duplicate SEC rows", before-len(t), flush=True)
    if t.duplicated(DOC).any():
        raise ValueError("Conflicting SEC history for the same company and accession")
    t["filed"] = pd.to_datetime(t.filed)
    t["items"] = t["items"].map(lambda x: "|".join(sorted(set(x.split(",")))))
    return t[[*DOC, "filed", "bulk_utc", "items"]]


def possible(t, files):
    x = t[t.previous_full][[*DAYS, "previous"]]
    clocks = pd.concat([x[DAYS].assign(filed=x[key]) for key in ["previous", "date"]], ignore_index=True)
    hits = clocks.merge(files, on=["cik", "filed"], how="inner", validate="m:m")
    assert not hits.duplicated(["date", *DOC]).any()
    # The directory only establishes which index pages must be checked.
    # A two-day group with no non-2.02 filing can never have a signal.
    non_result = ~hits["items"].str.contains(r"(?:^|\|)2\.02(?:\||$)")
    hits["potential"] = non_result
    keep = hits.groupby(DAYS).potential.transform("any")
    return hits.loc[keep].sort_values(["date", *DOC]).reset_index(drop=True)


def page(cik, accession, pinned=None):
    info = detail.fetch(cik, accession, pinned)
    dest = detail.FOLDER/f"{cik}-{accession}"
    suffix = ".html.gz" if info["url"].endswith(".html") else ".htm.gz"
    path = Path(str(dest)+suffix)
    raw = gzip.decompress(path.read_bytes()) if path.exists() else b""
    if not raw and pinned is None and info["url"].endswith(".html"):
        return page(cik, accession, info["url"][:-1])
    ids = re.findall(r"\bItem\s+(\d+\.\d+):", as_text(raw))
    info["index_items"] = "|".join(sorted(set(ids)))
    return info


def collect(matches, pinned=None):
    detail.FOLDER.mkdir(exist_ok=True, parents=True)
    keys = matches[DOC].drop_duplicates().sort_values(DOC)
    if pinned is not None:
        keys = keys.merge(pinned[DOC+["url"]], how="left", on=DOC, validate="1:1")
        assert keys.url.notna().all()
    results = []
    for i, x in enumerate(keys.itertuples(), 1):
        info = page(x.cik, x.accession, getattr(x, "url", None))
        results.append(info)
        if i % 100 == 0:
            print("Filing indexes", i, "/", len(keys), flush=True)
    return pd.DataFrame(results)


def decision(observed, t):
    """Classify a scheduled issuer once, including all 8-Ks in its matching group."""
    x = observed.merge(t[[*DAYS, "previous"]], on=DAYS, validate="m:1")
    x["confirmed"] = (x.exact_id.eq(1) & x.issuer_present.eq(1)
                      & x.detail_et.notna() & x["items"].eq(x.index_items))
    accepted = pd.to_datetime(x.detail_et)
    x["overnight"] = accepted.between(x.previous+pd.Timedelta(hours=16),
                                     x.date+pd.Timedelta(hours=9, minutes=15))
    x["veto"] = x.overnight & ~x.potential
    x["match"] = x.overnight & x.potential
    grouped = x.groupby(DAYS).agg(documents=("accession", "size"), checked=("confirmed", "sum"),
                                   other=("match", "sum"), earnings=("veto", "sum")).reset_index()
    index = x[x.match].sort_values(["detail_et", "accession"]).drop_duplicates(DAYS)
    grouped = grouped.merge(index[DAYS+["accession"]], how="left", on=DAYS, validate="1:1")
    out = t.merge(grouped, on=DAYS, how="left", validate="1:1")
    for field in ("documents", "checked", "other", "earnings"):
        out[field] = out[field].fillna(0).astype(int)
    out["status"] = np.select([
        ~out.previous_full, out.documents.eq(0), out.documents.ne(out.checked),
        out.earnings.gt(0) | out.results.notna(), out.other.eq(0)],
        ["short_prior", "no_eligible_form", "unverified", "earnings", "outside_clock"],
        default="qualifies")
    out.loc[out.status.ne("qualifies"), "accession"] = np.nan
    assert out.accession.notna().equals(out.status.eq("qualifies"))
    return out, x.drop(columns="previous")


def facts(t, *, rebuild=False, download=False):
    if rebuild:
        if not (FOLDER/"filings.csv.gz").exists():
            raise FileNotFoundError("Run material_bulk.py separately, or omit --rebuild")
        hits = possible(t, directory())
        frozen = hits[[*DOC, "filed", "bulk_utc", "items"]].drop_duplicates().sort_values(DOC)
        print("Potential documents", len(frozen), "observations", len(hits), flush=True)
        if FILINGS.exists():
            ref = pd.read_csv(FILINGS, parse_dates=["filed"], keep_default_na=False)
            pd.testing.assert_frame_equal(frozen.reset_index(drop=True), ref)
        else:
            publish(frozen, FOLDER/FILINGS.name)
        assert len(hits) == len(possible(t, frozen))
    else:
        pin = FILINGS if FILINGS.exists() else FOLDER/FILINGS.name
        hits = possible(t, pd.read_csv(pin, parse_dates=["filed"], keep_default_na=False))
    if download:
        ref = pd.read_csv(PAGES, keep_default_na=False) if PAGES.exists() else None
        captured = collect(hits, ref)
        if ref is None:
            publish(captured, FOLDER/PAGES.name)
        else:
            pd.testing.assert_frame_equal(ref, captured)
    index = PAGES if PAGES.exists() else FOLDER/PAGES.name
    if not index.exists():
        return None
    checked = pd.read_csv(index, na_values=[""], keep_default_na=False)
    assert not checked.duplicated(DOC).any() and len(hits[DOC].drop_duplicates()) == len(checked)
    observed = hits.merge(checked, on=DOC, how="left", validate="m:1")
    assert observed.url.notna().all()
    return decision(observed, t)


def prepare(root=OUT, rebuild=False, download=False, candidates_only=False):
    t = stock_days(root)
    FOLDER.mkdir(exist_ok=True, parents=True)
    publish(t, FOLDER/"roster.csv.gz")
    print("Non-missing historical L", len(t), "earnings-coded", t.results.notna().sum(), flush=True)
    if candidates_only:
        return
    q = facts(t, rebuild=rebuild, download=download)
    if q is not None:
        sample, pages = q
        print("Matched events", len(pages), "states", sample.status.value_counts().to_dict(), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--rebuild", action="store_true")
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--candidates-only", action="store_true")
    prepare(**vars(cli.parse_args()))
