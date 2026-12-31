"""Recheck both kinds of anomalous EDGAR dates, independently of P&L.

The OPM schedule observed dates below cover only the two actual holidays
in question. They should never be used to predict EDGAR availability.
"""
import argparse
import gzip
from pathlib import Path
import time

import pandas as pd

import availability_io as aio
from inputs import HOME
import material_io
import release_check
from scoring import OUT, publish


PIN = HOME/"filing_exceptions.csv"
BACK = HOME/"filing_prior.csv"
DAYS = ["date", "cik"]
KEY = DAYS+["accession"]


def holiday(d):
    """Second Monday in October or the observed federal Veterans Day."""
    if d.month == 10 and d.weekday() == 0 and 8 <= d.day <= 14:
        return "Columbus Day"
    v = pd.Timestamp(d.year, 11, 11)
    if d == v + pd.Timedelta(days={5: -1, 6: 1}.get(v.weekday(), 0)):
        return "Veterans Day"
    raise ValueError(f"{d.date()} not one of the two expected holidays")


def capture(src, refs, pin):
    release_check.FOLDER.mkdir(exist_ok=True, parents=True)
    links = {} if refs is None else dict(zip(refs.accession, refs.url, strict=True))
    data = []
    for r in src.itertuples():
        info = material_io.page(r.cik, r.accession, links.get(r.accession))
        path = release_check.FOLDER/f"{r.cik}-{r.accession}.{info['url'].split('.')[-1]}.gz"
        raw = gzip.decompress(path.read_bytes())
        stamp = r.accepted.strftime("%Y-%m-%d %H:%M:%S")
        day = aio.page_day(raw, r.accession, stamp)
        assert info["detail_et"] == stamp and day == r.filed, (r, info)
        data.append(dict(**info, page_filed=day))
        if len(data) % 10 == 0:
            print("EDGAR exception details", len(data), flush=True)
        time.sleep(.28)
    path = aio.FOLDER/pin.name
    publish(pd.DataFrame(data), path)
    if refs is not None:
        pd.testing.assert_frame_equal(pd.read_csv(path), refs, check_exact=True)
    return pd.read_csv(path)


def reference(a, path, download=False):
    prior = path == BACK
    mask = a.filed.lt(a.accepted.dt.normalize()) if prior else a.filed.gt(a.date)
    src = a.loc[mask, KEY+["accepted", "filed"]].copy()
    if prior:
        assert len(src) == 15
    else:
        assert len(src) == 60 and src.date.nunique() == 18
    refs = pd.read_csv(path) if path.exists() else None
    if download:
        refs = capture(src, refs, path)
    y = src.merge(refs, on=aio.KEY, how="left", validate="1:1")
    assert len(refs) == len(y) and y[["exact_id", "issuer_present", "item_202"]].eq(1).all().all()
    assert y.index_items.str.split("|").map(lambda z: "2.02" in z).all()
    assert pd.to_datetime(y.detail_et).equals(y.accepted)
    assert pd.to_datetime(y.page_filed).equals(y.filed)
    for r in y.itertuples():
        url = release_check.address(r.cik, r.accession)
        assert r.url in (url, url[:-1])
    if prior:
        y["days_before_receipt"] = (y.accepted.dt.normalize()-y.filed).dt.days
        assert y.days_before_receipt.gt(0).all()
        return y
    y["holiday"] = y.date.map(holiday)
    assert (y.accepted < y.date).all()
    assert (y.accepted-y.accepted.dt.normalize() > pd.Timedelta(hours=17, minutes=30)).all()
    return y


def exposures(y, root, dimension="holiday"):
    d = root/"test"
    def select(file, cols):
        return pd.read_csv(d/file, parse_dates=["date"], usecols=cols,
                           dtype={"event": str, "accession": str}, low_memory=False)
    def counts(cols, t):
        k = t.groupby(cols).size()
        return k.reindex(pd.MultiIndex.from_frame(y[cols]), fill_value=0).to_numpy()
    a = select("release_reach.csv.gz", KEY+["mapped", "identified", "liquid", "ready"])
    z = y[KEY+["detail_et", "filed", dimension, "url"]].merge(
        a, on=KEY, how="left", validate="1:1", indicator=True)
    z["in_primary"] = z.pop("_merge").eq("both").astype(int)
    assert z.in_primary.sum() == (39 if dimension == "holiday" else 9)
    for kind, file in (("completed", "rerank_trades.csv.gz"), ("missed", "rerank_missed.csv")):
        cols = DAYS+["rule", "pool"]
        t = select(file, cols+(["event"] if kind == "completed" else []))
        t = t[t.rule.str.startswith("N.")].copy()
        if kind == "completed":
            check = t.merge(y[KEY], on=DAYS)
            assert check.event.eq(check.accession).all()
        z["rerank_"+kind] = counts(DAYS, t)
    cols = ["date", "accession"]
    z["edge_candidates"] = counts(cols, select("edges_candidates.csv.gz", cols))
    return z


def emit(root, frame, name, dimension, verify):
    df = exposures(frame, root, dimension)
    path = root/"test"/name
    if verify:
        published = pd.read_csv(path, parse_dates=["date", "filed"])
        pd.testing.assert_frame_equal(published, df, check_exact=True, check_dtype=False)
    else:
        publish(df, path)
    print("SEC exceptions", df[dimension].value_counts().to_dict(),
          df[["identified", "liquid", "rerank_completed", "rerank_missed", "edge_candidates"]].sum().to_dict())


def run(root=OUT, download=False, verify=False):
    a = aio.read(aio.PIN)
    emit(root, reference(a, PIN, download), "publication_exceptions.csv", "holiday", verify)
    if download or BACK.exists():
        emit(root, reference(a, BACK, download), "publication_prior.csv", "days_before_receipt", verify)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.out, args.download, args.verify)
