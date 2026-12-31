"""Verify the timing and issuer of each selected announcement.

Post-primary diagnostic. The small public filing facts, as seen on the date
of collection, serve as replay inputs. Raw, mutable SEC pages are optional.
"""
import argparse
import gzip
from pathlib import Path
import re
import time
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd

from inputs import CACHE, HOME, UA, RAW
from market import sessions
from notices import as_text
from scoring import OUT, publish

FOLDER = CACHE/"releases"
CALENDAR = sessions("2014-12-01", "2026-12-30")
KEYS = ["cik", "accession"]


def headers():
    x = pd.read_parquet(RAW/"announcements.parquet",
        columns=["cik", "accession_number", "announced_at", "acceptance_source", "form", "items"])
    x = x[x.form.eq("8-K") & x.acceptance_source.eq("filing_header") &
          x["items"].str.contains(r"(?:^|,)\s*2\.02\s*(?:,|$)")].copy()
    x["cik"] = x.cik.astype(int)
    x["reported_et"] = x.announced_at.dt.tz_convert("America/New_York").dt.tz_localize(None)
    t = x.rename(columns={"accession_number": "accession"})[KEYS+["reported_et"]]
    if t.duplicated(KEYS).any():
        raise ValueError("Duplicate company and accession")
    return t


def primary(root):
    trades = []
    for w in ["develop", "validate", "test"]:
        folder = "test" if w == "test" else "validate"
        t = pd.read_csv(root/folder/w/"trades.csv.gz", keep_default_na=False, dtype={"event": str}, low_memory=False)
        trades.append(t[t.rule.eq("N.up")])
    ids = pd.read_csv(root/"test/stock_links.csv.gz", keep_default_na=False)
    on = ["rule", "symbol", "date", "window"]
    t = pd.concat(trades, ignore_index=True).merge(ids[on+["cik"]], on=on, how="left", validate="1:1")
    assert len(t) == 1718 and t.cik.gt(0).all() and t.event.is_unique
    return t


def later(root, sample="later"):
    t = pd.read_csv(root/f"test/{sample}_trades.csv.gz", keep_default_na=False)
    return t[t.rule.str.startswith("N.") & t.scenario.eq("base")].assign(window=sample)


def address(cik, accession):
    return ("https://www.sec.gov/Archives/edgar/data/"
            f"{cik}/{accession.replace('-', '')}/{accession}-index.html")


def details(raw, cik, accession):
    text = as_text(raw)
    match = re.search(r"\bAccepted\s+(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", text)
    companies = {int(s) for s in re.findall(r"\bCIK\s*:\s*0*(\d+)", text, re.I)}
    return dict(detail_et=match[1] if match else "", issuer_present=int(cik in companies),
                companies=len(companies), exact_id=int(accession in text), item_202=int("Item 2.02" in text),
                ex_99=int(bool(re.search(r"\bEX-99\b", text, re.I))))


def fetch(cik, accession, pinned=None):
    base = address(cik, accession)
    alternatives = {base: FOLDER/f"{cik}-{accession}.html.gz",
                    base[:-1]: FOLDER/f"{cik}-{accession}.htm.gz"}
    url = pinned or next((u for u, f in alternatives.items() if f.exists()), base)
    file = alternatives[url]
    if not file.exists():
        for i in range(5):
            try:
                with urlopen(Request(url, headers={"User-Agent": UA}), timeout=45) as r:
                    body = r.read()
                    if not details(body, cik, accession)["detail_et"]:
                        raise IOError("Missing receipt time")
                with gzip.open(file, "wb") as stream:
                    stream.write(body)
                break
            except OSError as err:
                if getattr(err, "code", 0) in (403, 404):
                    print(accession, err, flush=True)
                    break
                # EDGAR exposes both .html and .htm index documents. Some
                # older .html names return gateway errors. Use the other
                # public index after a retry, and pin the URL actually used.
                if i == 1 and pinned is None and getattr(err, "code", 0) in (500, 502, 503, 504):
                    print(accession, err, "checking alternate SEC index", flush=True)
                    url = base[:-1]
                    file = alternatives[url]
                if i == 4:
                    raise
                time.sleep(5*2**i)
        time.sleep(.65)
    data = gzip.decompress(file.read_bytes()) if file.exists() else b""
    return dict(cik=cik, accession=accession, url=url, **details(data, cik, accession))


def census(keys, sample, download):
    name = f"release_{sample}_inputs.csv.gz"
    if download:
        FOLDER.mkdir(exist_ok=True, parents=True)
        rows = []
        pinned = (pd.read_csv(HOME/name).set_index(KEYS).url.to_dict() if (HOME/name).exists() else {})
        for f in keys.itertuples():
            rows.append(fetch(int(f.cik), f.accession, pinned.get((int(f.cik), f.accession))))
            if len(rows) % 50 == 0:
                print(sample, len(rows), "of", len(keys), flush=True)
        publish(pd.DataFrame(rows), CACHE/name)
    source = (HOME/name) if (HOME/name).exists() else CACHE/name
    tab = pd.read_csv(source, keep_default_na=False)
    if download:
        pd.testing.assert_frame_equal(tab, pd.read_csv(CACHE/name, keep_default_na=False))
    pd.testing.assert_frame_equal(keys, tab[KEYS])
    return tab


def check_clocks(x):
    d = pd.to_datetime(x.date)
    i = CALENDAR.dates.get_indexer(d)
    if not (np.all(i > 0) and CALENDAR.full[i].all() and CALENDAR.full[i-1].all()):
        raise ValueError("Nonstandard report interval")
    first = CALENDAR.dates[i-1]+pd.Timedelta(hours=16)
    last = d+pd.Timedelta(hours=9, minutes=15)
    x = x.copy()
    actual = pd.to_datetime(x.detail_et)
    if not x.reported_et.between(first, last).all():
        raise ValueError("Announcement outside trading window")
    x["time_match"] = actual.eq(x.reported_et).astype(int)
    x["right_day"] = actual.between(first, last).astype(int)
    x["verified"] = x[["time_match", "right_day", "issuer_present", "exact_id", "item_202"]].min(axis=1)
    x["timing"] = np.where(x.reported_et >= d, "same_morning", "earlier")
    x["break_days"] = (d-x.reported_et.dt.normalize()).dt.days
    x["minutes_before"] = (last+pd.Timedelta(minutes=30)-x.reported_et).dt.total_seconds()/60
    # Retain exact seconds despite the general CSV writer's date formatting.
    x["reported_et"] = x.reported_et.dt.strftime("%Y-%m-%d %H:%M:%S")
    return x


def explain(x):
    groups = []
    for (w, rule), t in x.groupby(["window", "rule"]):
        for label, g in [("all", t), ("same_morning", t[t.timing == "same_morning"]),
                         ("earlier", t[t.timing == "earlier"]), ("long_break", t[t.break_days > 1]),
                         ("unverified", t[t.verified == 0]), ("no_ex99", t[t.ex_99 == 0]),
                         ("best_pnl", t.nlargest(5, "pnl")), ("best_weighted", t.nlargest(5, "contribution")),
                         ("worst_pnl", t.nsmallest(5, "pnl")), ("worst_weighted", t.nsmallest(5, "contribution"))]:
            groups.append(dict(window=w, rule=rule, subset=label, trades=len(g), days=g.date.nunique(),
                          checked=g.verified.sum(), exhibits=g.ex_99.sum(),
                          joint_filings=g.companies.gt(1).sum(), symbols=g.symbol.nunique(),
                          pnl_usd=g.pnl.sum(), contribution_bp=g.contribution.sum()*10000,
                          median_net_bp=g.net_bp.median(), mean_net_bp=g.net_bp.mean()))
    return pd.DataFrame(groups)


def run(root=OUT, sample="primary", download=False):
    x = primary(root) if sample == "primary" else later(root, sample)
    x = x.rename(columns={"event": "accession"})
    x["cik"] = x.cik.astype(int)
    cols = ["window", "rule", "date", "symbol", *KEYS, "pnl", "contribution", "net_bp"]
    x = x[cols].merge(headers(), how="left", on=KEYS, validate="m:1")
    keys = x[KEYS].drop_duplicates().sort_values(KEYS).reset_index(drop=True)
    links = census(keys, sample, download)
    z = check_clocks(x.merge(links, how="left", on=KEYS, validate="m:1"))
    s = root/"test"
    publish(z.drop(columns="url"), s/f"release_{sample}.csv.gz", precision="%.12g")
    publish(explain(z), s/f"release_{sample}_summary.csv")
    print(sample, len(z), "trades,", len(keys), "unique filings,", z.verified.sum(),
          "matched trades,", z.ex_99.sum(), "with EX-99", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--sample", choices=["primary", "later", "summer"], default="primary")
    cli.add_argument("--download", action="store_true")
    run(**vars(cli.parse_args()))
