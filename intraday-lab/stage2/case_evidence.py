"""Two-sided extreme cases: SEC primary documents and contemporaneous SPY.

The deterministic selection is explicitly retrospective and cannot affect
a signal. The optional online audit records only dates, links and checksums.
"""
import argparse
import gzip
import hashlib
from pathlib import Path
import re
import time

import numpy as np
import pandas as pd

from inputs import CACHE, HOME, read_url
from ledger import CAL
from notices import as_text
import release_check as detail
from scoring import OUT, publish
from stock_rules import records

PIN = HOME/"case_documents.csv"
FOLDER = CACHE/"cases"


def sample(root):
    f = pd.read_csv(root/"test/test/trades.csv.gz", keep_default_na=False, dtype={"event": str},
                    parse_dates=["date"], low_memory=False)
    t = f[f.rule.eq("N.up")].copy()
    t["best"] = t.pnl.rank(ascending=False, method="first").astype(int)
    t["worst"] = t.pnl.rank(method="first").astype(int)
    r = t.groupby("date").contribution.sum()
    t["day"] = np.select([t.date.eq(r.idxmax()), t.date.eq(r.idxmin())], ["best", "worst"], default="other")
    t = t[t.best.le(5) | t.worst.le(5) | t.day.ne("other")].sort_values("date")
    x = pd.read_csv(root/"test/stock_links.csv.gz", parse_dates=["date"])
    s = t.merge(x[["symbol", "date", "rule", "cik"]], on=["symbol", "date", "rule"],
                validate="1:1", how="left")
    assert s.event.is_unique and s.cik.gt(0).all() and s.exit_min.eq(385).all()
    return s


def links(blob, cik, accession, *, earnings=True):
    html = blob.decode("utf-8", errors="replace")
    prefix = f"/Archives/edgar/data/{cik}/{accession.replace('-', '')}/"
    items = sorted(set(re.findall(r"\bItem\s+(\d+\.\d+):", as_text(blob))))
    if earnings:
        assert "2.02" in items
    else:
        assert set(items).intersection({"2.02", "7.01", "8.01"})
    result = []
    for row in re.findall(r"<tr\b.*?</tr>", html, flags=re.S | re.I):
        match = re.search(r'<a href="(?:/ix\?doc=)?(/Archives/edgar/data/[^"]+?)"', row)
        if not match:
            continue
        path = match[1]
        if not path.startswith(prefix) or not re.fullmatch(r"[a-zA-Z0-9._-]+\.html?", path[len(prefix):]):
            continue
        kind = re.search(r">\s*(8-K|EX-99(?:\.\d+)?)\s*</td>", row, flags=re.I)
        if kind:
            result.append((kind[1].upper(), "https://www.sec.gov"+path))
    assert result[0][0] == "8-K" and len(result) >= 1
    return "|".join(items), result


def audit(row):
    cik, accession = int(row.cik), row.event
    files = list(detail.FOLDER.glob(f"{cik}-{accession}.htm*.gz"))
    if not files:
        detail.fetch(cik, accession)
        files = list(detail.FOLDER.glob(f"{cik}-{accession}.htm*.gz"))
    f, = files
    data = gzip.decompress(f.read_bytes())
    stamp = detail.details(data, cik, accession)
    assert stamp["issuer_present"] and stamp["item_202"] and stamp["exact_id"]
    tags, urls = links(data, cik, accession)
    out = []
    for item, link in urls[:2]:
        key = FOLDER/(accession+"-"+link.split("/")[-1]+".gz")
        if not key.exists():
            time.sleep(1.)
            blob = read_url(link).getvalue()
            if b"<html" not in blob.lower():
                raise ValueError(f"{link} unexpected document type")
            key.write_bytes(gzip.compress(blob, mtime=0))
        body = gzip.decompress(key.read_bytes())
        out.append(dict(symbol=row.symbol, cik=cik, event=accession, time_et=stamp["detail_et"], items=tags,
                        kind=item, url=link, bytes=len(body), sha256=hashlib.sha256(body).hexdigest()))
    print(row.symbol, accession, tags, len(out), flush=True)
    return out


def proxy(rows):
    out = []
    for month, z in rows.groupby(rows.date.dt.strftime("%Y-%m")):
        data = records(month, "opening")
        spy = data[data.symbol.eq("SPY")].set_index("i")
        for r in z.itertuples():
            pair = spy.loc[CAL.dates.get_loc(r.date)]
            assert np.isfinite(pair.o16) and pair.t385 == 385
            delta = 1e4*(pair.x385/pair.o16-1.)
            out.append(dict(event=r.event, spy_gross_bp=delta, gross_less_spy_bp=r.gross_bp-delta))
    return pd.DataFrame(out)


def run(root=OUT, download=False):
    selected = sample(root)
    if download:
        detail.FOLDER.mkdir(exist_ok=True, parents=True)
        FOLDER.mkdir(exist_ok=True, parents=True)
        frame = pd.DataFrame([entry for row in selected.itertuples() for entry in audit(row)])
        publish(frame, FOLDER/PIN.name)
        if PIN.exists():
            pd.testing.assert_frame_equal(pd.read_csv(PIN), frame)
    docs = pd.read_csv(PIN if PIN.exists() else FOLDER/PIN.name)
    first = docs[docs.kind.eq("8-K")].drop(columns=["kind", "bytes", "sha256"])
    main = selected.merge(first, on=["event", "symbol", "cik"], how="left", validate="1:1")
    assert len(main) == len(first) and main.url.notna().all()
    result = main.merge(proxy(main), on="event", validate="1:1")
    cols = ("date symbol event time_et items best worst day qty gross_bp net_bp spy_gross_bp "
            "gross_less_spy_bp pnl contribution url").split()
    publish(result[cols].sort_values(["date", "symbol"]), root/"test/event_cases.csv", precision="%.14g")
    print("Selected", len(selected), "transactions and", len(docs), "case documents")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--download", action="store_true")
    run(**vars(cli.parse_args()))
