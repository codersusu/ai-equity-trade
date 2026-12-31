"""Freeze EDGAR filing dates against the existing announcement identifiers.

No prices or profit fields are used. A printed filing date is NOT treated as
a dissemination timestamp. Optional --rebuild needs the verified ZIP-derived
material directory, original announcement headers and cached filing pages.
"""
import argparse
import gzip
from pathlib import Path
import re

import pandas as pd

from accepted_io import known
import earlier
from inputs import CACHE, HOME
import material_io
from notices import as_text
import release_check
from scoring import OUT, publish

FOLDER = CACHE/"availability"
PIN = HOME/"filing_days.csv.gz"
KEY = ["cik", "accession"]
CAL = material_io.CAL


def read(path):
    return pd.read_csv(path, parse_dates=["date", "filed", "page_filed", "accepted"],
                       keep_default_na=False, na_values=[""])


def scope():
    x = earlier.announcements(CAL)
    x["date"] = CAL.dates[x.i]
    keep = (x.date.between("2012-01-01", "2026-03-31") | x.date.between("2026-07-01", "2026-12-22"))
    t = x.loc[keep, ["date", *KEY, "reported_et"]].rename(columns={"reported_et": "accepted"})
    assert not t.duplicated(KEY).any() and not t.duplicated(["date", "cik"]).any()
    return t.sort_values(["date", "cik"]).reset_index(drop=True)


def page_day(raw, accession, accepted):
    content = as_text(raw)
    assert accession in content and accepted in content
    day = re.search(r"\bFiling Date\s+(\d{4}-\d\d-\d\d)\b", content)
    if not day:
        raise ValueError(f"No SEC filing date for {accession}")
    return pd.Timestamp(day[1])


def from_sources():
    base = scope()
    source = material_io.directory()
    s = source[source["items"].str.split("|").map(lambda v: "2.02" in v)]
    x = base.merge(s[[*KEY, "filed"]], on=KEY, how="left", validate="1:1")
    observed = []
    for r in known().itertuples():
        path = release_check.FOLDER/f"{r.cik}-{r.accession}.{r.url.split('.')[-1]}.gz"
        raw = gzip.decompress(path.read_bytes())
        d = page_day(raw, r.accession, r.detail_et)
        observed.append(dict(cik=r.cik, accession=r.accession, page_filed=d))
    x = x.merge(pd.DataFrame(observed), on=KEY, how="left", validate="1:1")
    x["accepted"] = x.accepted.dt.strftime("%Y-%m-%d %H:%M:%S")
    return x


def verify(t, root):
    assert not t.duplicated(KEY).any() and not t.duplicated(["date", "cik"]).any()
    pages = t[t.page_filed.notna()].sort_values(["accepted", "accession"])
    fixed = known()
    assert len(pages) == 2081 and pages.accession.tolist() == fixed.accession.tolist()
    assert pages.accepted.tolist() == pd.to_datetime(fixed.detail_et).tolist()
    main = t[t.date.between("2015-01-01", "2026-03-31")]
    reference = pd.read_csv(root/"test/release_reach.csv.gz", parse_dates=["date"],
                            usecols=["date", *KEY])
    assert len(main) == len(reference) == 182259
    assert len(main.merge(reference, on=["date", *KEY], validate="1:1")) == len(main)
    d = CAL.dates.get_indexer(t.date)
    assert (d > 0).all() and CAL.full[d].all() and CAL.full[d-1].all()
    assert t.accepted.between(CAL.dates[d-1]+pd.Timedelta(hours=16),
                              t.date+pd.Timedelta(hours=9, minutes=15)).all()
    print("SEC filing dates:", len(t), "scheduled, missing", t.filed.isna().sum(),
          "checked", len(pages), "index differences", pages.filed.ne(pages.page_filed).sum(),
          "after trading day", t.filed.gt(t.date).sum(), flush=True)


def run(root=OUT, rebuild=False):
    if rebuild:
        FOLDER.mkdir(parents=True, exist_ok=True)
        publish(from_sources(), FOLDER/PIN.name)
        if PIN.exists():
            pd.testing.assert_frame_equal(read(FOLDER/PIN.name), read(PIN), check_exact=True)
    data = read(PIN if PIN.exists() else FOLDER/PIN.name)
    verify(data, root)
    return data


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    cli.add_argument("--rebuild", action="store_true")
    args = cli.parse_args()
    run(args.out, args.rebuild)
