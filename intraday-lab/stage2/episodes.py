"""Repeated positions and prior filings. Fixed-dollar attribution only."""
import argparse
import gzip
import hashlib
from pathlib import Path
import time

import numpy as np
import pandas as pd

from case_evidence import links
import episode_io as src
from inputs import HOME, read_url
import release_check as detail
from scoring import OUT, publish

DOCS = HOME/"episode_documents.csv"
KEY = ["window", "cik"]


def group_by_issuer(book):
    x = book.sort_values(KEY+["day", "symbol"]).reset_index(drop=True)
    change = x.groupby(KEY).day.diff()
    x["first"] = (change.isna() | change.gt(5)).astype(int)
    x["episode"] = x.groupby(KEY)["first"].cumsum()
    ids = KEY+["episode"]
    x["start_date"] = x.groupby(ids).date.transform("min")
    x["length"] = x.groupby(ids).day.transform("size")
    x["net_in_group"] = x.groupby(ids).pnl.transform("sum")
    return x.sort_values(["date", "symbol"]).reset_index(drop=True)


def cases(book):
    t = book[book.window.eq("test")].copy()
    a = t.sort_values(["pnl", "date", "symbol"], ascending=[False, True, True]).head(5)
    b = t.sort_values(["pnl", "date", "symbol"]).head(5)
    out = pd.concat([a.assign(tail="highest"), b.assign(tail="lowest")], ignore_index=True)
    assert len(out) == 10 and not out.duplicated(["date", "symbol"]).any()
    return out


def audit(sample):
    """Retain the first HTML attachment; do not infer missing contents."""
    rows = []
    used = sample[sample.kind.isin(["overnight", "prior"])].drop_duplicates(src.DOC)
    pages = src.read(src.local(src.PAGES)).set_index(src.DOC, verify_integrity=True)
    for t in used.itertuples():
        cik, code = int(t.cik), t.accession
        url = pages.at[(cik, code), "url"]
        info = detail.fetch(cik, code, url)
        assert info["detail_et"] == t.accepted and info["issuer_present"] and info["exact_id"]
        ext = "html" if url.endswith(".html") else "htm"
        path = detail.FOLDER/f"{cik}-{code}.{ext}.gz"
        raw = gzip.decompress(path.read_bytes())
        items, sources = links(raw, cik, code, earnings=False)
        assert sources[0][0] == "8-K" and items == t.items
        attachments = [s for s in sources if s[0].startswith("EX-99")]
        for kind, address in sources[:1]+attachments[:1]:
            key = src.FOLDER/(code+"-"+address.split("/")[-1]+".gz")
            if not key.exists():
                time.sleep(1.)
                text = read_url(address).getvalue()
                if b"<html" not in text.lower():
                    raise ValueError(f"{address} is not an HTML document")
                key.write_bytes(gzip.compress(text, mtime=0))
            blob = gzip.decompress(key.read_bytes())
            rows.append(dict(cik=cik, accession=code, kind=kind, url=address, bytes=len(blob),
                             sha256=hashlib.sha256(blob).hexdigest()))
        print("Read", t.symbol, code, t.items, len(sources[:1]+attachments[:1]), "documents", flush=True)
    return pd.DataFrame(rows, columns=["cik", "accession", "kind", "url", "bytes", "sha256"])


def remove_positive(x, keys, number):
    return x.pnl.sum()-x.groupby(keys).pnl.sum().clip(lower=0).nlargest(number).sum()


def stats(t):
    first = t[t["first"].eq(1)]
    values = dict(orders=len(t), dates=t.date.nunique(), issuers=t.cik.nunique(), episodes=len(first),
                  repeated_episodes=first.length.gt(1).sum(), max_length=first.length.max(),
                  net_usd=t.pnl.sum(), first_usd=first.pnl.sum(), subsequent_usd=t.loc[t["first"].eq(0), "pnl"].sum())
    for name in ("overnight", "prior", "none", "unknown"):
        subset = t[t.kind.eq(name)]
        values[name] = len(subset)
        values[name+"_usd"] = subset.pnl.sum()
    for name, keys in [("group", ["cik", "episode"]), ("issuer", ["cik"])]:
        for i in [1, 5]:
            values[f"ex_{name}{i}_usd"] = remove_positive(t, keys, i)
    return values


def run(root=OUT, download=False):
    book = src.orders(root)
    t = group_by_issuer(src.annotated(book))
    sample = cases(t)
    if download:
        docs = audit(sample)
        if DOCS.exists():
            pd.testing.assert_frame_equal(docs, src.read(DOCS))
        else:
            publish(docs, src.local(DOCS))
    docs = src.read(src.local(DOCS))
    assert not docs.duplicated(src.DOC+["kind"]).any()
    found = sample[sample.kind.isin(["overnight", "prior"])]
    assert set(zip(found.cik, found.accession)) == set(zip(docs.cik, docs.accession))
    assert docs.kind.eq("8-K").sum() == len(found.drop_duplicates(src.DOC))
    totals = [dict(window=w, **stats(t[t.window.eq(w)])) for w in src.PERIODS]
    sample = sample.merge(docs.groupby(src.DOC).size().rename("documents").reset_index(),
                          on=src.DOC, how="left", validate="m:1")
    sample["documents"] = sample.documents.fillna(0).astype(int)
    for name, frame in {"episodes.csv.gz": t, "episode_summary.csv": pd.DataFrame(totals),
                        "episode_cases.csv": sample}.items():
        publish(frame, root/"test"/name, precision="%.15g")
    print("Fixed orders", len(t), "filings", t.accession.replace("", np.nan).nunique(),
          "document checks", len(docs))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--download", action="store_true", help="inspect and compare the selected cases")
    run(**vars(cli.parse_args()))
