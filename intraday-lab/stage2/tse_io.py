"""Dated TSE regular-way half-day prices for Tokyo plans. Optional PDF audit.

Store only the specific requested security-date observations in the private
cache. Keep just the provenance and the derived tests in the public project.
Needs pdftotext (Poppler) for an explicit --download. No credentials.
"""
import argparse
import hashlib
from http.client import IncompleteRead
import json
from pathlib import Path
import re
import subprocess
import time
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd

from inputs import CACHE, HOME, UA, read_url
from pacific_io import TOKYO
from scoring import OUT, publish

FOLDER = CACHE/"tse"
PIN = HOME/"tse_sources.csv"
BASE = "https://www.jpx.co.jp"
INDEX = BASE+"/automation/markets/statistics-equities/daily/json/"
COLS = [when+"_"+val for when in ("am", "pm") for val in ("o", "h", "l", "c")]


def calendar(month):
    if month == "202608":
        url = INDEX+"e_tsedaily_report_202608.html"
        s = read_url(url).getvalue().decode("utf-8")
        rows = re.findall(r'href="(/english/markets/statistics-equities/daily/[a-z0-9-]+/stq_(\d{8})\.pdf)"', s)
        return {day: BASE+ref for ref, day in rows}
    data = json.loads(read_url(INDEX+f"tsedaily_report_{month}.json").getvalue())
    pairs = {r["TradeDate"]: BASE+r["Stocks"] for r in data["TableDatas"] if r["Stocks"]}
    for day, link in pairs.items():
        assert link == BASE+f"/automation/markets/statistics-equities/daily/files/{month}/stq_{day}.pdf"
    return pairs


def plans(root):
    data = []
    for source in ("tokyo", "direct_jp"):
        frame = pd.read_csv(root/"test"/f"{source}_plans.csv.gz", dtype={"event": str},
                            parse_dates=["date"], float_precision="round_trip")
        data.append(frame.assign(source=source))
    t = pd.concat(data, ignore_index=True)
    loc = TOKYO.get_indexer(t.date)
    assert (loc > 0).all() and len(t) == 573+182
    t["prior"] = TOKYO[loc-1]
    return t


def requests(t):
    x = pd.concat([t[["symbol", key]].rename(columns={key: "date"}) for key in ("date", "prior")])
    return {d.strftime("%Y%m%d"): sorted(set(f.symbol)) for d, f in x.groupby("date")}


def number(s):
    if s in ("－", "–", "-", "―", "—"):
        return np.nan
    assert re.fullmatch(r"[0-9,]+(?:\.[0-9]+)?", s), s
    return float(s.replace(",", ""))


def page_rows(pages, day, targets):
    """Use only the first auction-trades table, never ToSTNeT prices."""
    d = pd.to_datetime(day)
    date = rf"{d.year}年\s*0?{d.month}月\s*0?{d.day}日"
    wanted = set(targets)
    result = {}
    counter = 0
    assert "Auction Trades Regular Way" in " ".join(pages[0].split())
    for i, body in enumerate(pages, 1):
        header = " ".join(body[:2600].split())
        if "Final special quote" not in header or "morning trading session" not in header:
            continue
        if not re.search(date, header):
            raise ValueError(f"{day} page {i} has wrong date")
        for line in body.splitlines():
            # The exchange inserts a separate marker (e.g. D) between
            # code and unit on some dates. Never truncate a 5-digit code.
            match = re.match(r"^\s*([0-9][0-9A-Z]{3})\s+(?:[A-Z]{1,3}\s+)?100\s+", line)
            if not match:
                continue
            counter += 1
            symbol = match[1]+".T"
            if symbol not in wanted:
                continue
            if symbol in result:
                raise ValueError(f"{day}: ambiguous {symbol} in regular trades")
            parts = line.split()
            if len(parts) < 16:
                raise ValueError(f"{day}: unparsed {line}")
            try:
                fields = dict(zip(COLS, map(number, parts[-13:-5]), strict=True))
            except (AssertionError, ValueError):
                print("Investigate", i, line, flush=True)
                raise
            for k in ("am", "pm"):
                a, b, low, c = [fields[k+"_"+z] for z in ("o", "h", "l", "c")]
                if np.isfinite(a+b+low+c):
                    assert 0 < low <= min(a, c) <= max(a, c) <= b
            result[symbol] = dict(page=i, **fields)
    assert counter > 3000, (day, counter)
    return pd.DataFrame([dict(date=d, symbol=s, **result.get(s, {"page": 0})) for s in targets],
                        columns=["date", "symbol", "page", *COLS]), counter


def parse(blob, day, targets):
    if not blob.startswith(b"%PDF") or b"%%EOF" not in blob[-512:]:
        raise ValueError(f"{day}: incomplete PDF")
    raw = subprocess.run(["pdftotext", "-layout", "-f", "1", "-l", "210", "-", "-"],
                         input=blob, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if raw.returncode:
        raise ValueError(f"{day}: {raw.stderr[:600]!r}")
    return page_rows(raw.stdout.decode().split("\f"), day, targets)


def pieces(url, expected, width):
    """Some JPX downloads close without the final bytes. Check every range."""
    with urlopen(Request(url, method="HEAD", headers={"User-Agent": UA}), timeout=90) as r:
        count = int(r.headers["Content-Length"])
        modified = r.headers["Last-Modified"]
    if not modified or (expected is not None and count != expected):
        raise ValueError(f"{url}: changed PDF metadata")
    sections = []
    for lo in range(0, count, width):
        hi = min(count, lo+width)-1
        span = f"{lo}-{hi}"
        headers = {"User-Agent": UA, "Range": "bytes="+span, "If-Range": modified}
        for pause in (1, 2, 5, 15):
            time.sleep(pause)
            try:
                with urlopen(Request(url, headers=headers), timeout=90) as r:
                    if (r.status != 206 or r.headers.get("Last-Modified") != modified
                            or r.headers.get("Content-Range") != f"bytes {span}/{count}"):
                        raise ValueError(f"{url}: inconsistent metadata for {span}")
                    data = r.read()
                    if len(data) == hi-lo+1:
                        sections.append(data)
                        break
            except (OSError, IncompleteRead):
                if pause == 15:
                    raise
        else:
            raise OSError("Truncated section: "+span)
    return b"".join(sections)


def fetch_pdf(url, size, ranges=False):
    if ranges:
        data = pieces(url, size, 524_288)
        # Before the initial hash is fixed, also assemble independently
        # with different boundaries. Last-Modified is not a content hash.
        if size is None and data != pieces(url, len(data), 450_000):
            raise ValueError(f"{url}: independent assemblies differ")
        return data
    for pause in (1, 5, 15, 30):
        time.sleep(pause)
        blob = read_url(url, size).getvalue()
        if blob.startswith(b"%PDF") and b"%%EOF" in blob[-512:]:
            return blob
        print("Retry incomplete PDF", url, len(blob), flush=True)
    raise OSError("No complete report: "+url)


def capture(day, url, targets, blob):
    frame, count = parse(blob, day, targets)
    info = dict(day=day, url=url, bytes=len(blob), sha256=hashlib.sha256(blob).hexdigest(),
                calendar_rows=count, requested=len(targets), found=int(frame.page.gt(0).sum()))
    publish(frame, FOLDER/(day+".csv"), precision="%.17g")
    publish(pd.DataFrame([info]), FOLDER/(day+".meta"))
    print(day, len(targets), "requested", info["found"], "on the exchange report", flush=True)


def run(root=OUT, download=False, resume=False, ranges=False):
    FOLDER.mkdir(exist_ok=True, parents=True)
    selected = requests(plans(root))
    references = pd.read_csv(PIN, dtype={"day": str}).set_index("day") if PIN.exists() else None
    if not download and not resume:
        assert set(references.index) == set(selected)
        assert references.sha256.str.fullmatch(r"[0-9a-f]{64}").all()
        assert references.requested.to_dict() == {d: len(v) for d, v in selected.items()}
        print("Verified", len(selected), "TSE source references")
        return
    dates = ["20261026", "20261023"]
    dates.extend(d for d in sorted(selected) if d not in dates)
    index, provenance = {}, []
    for day in dates:
        targets = selected[day]
        record = FOLDER/(day+".meta")
        if not (resume and record.exists()):
            if not download:
                raise FileNotFoundError(record)
            if references is not None:
                url = references.at[day, "url"]
                size = int(references.at[day, "bytes"])
            else:
                if day[:6] not in index:
                    index[day[:6]] = calendar(day[:6])
                url, size = index[day[:6]][day], None
            if not url.startswith(BASE+"/") or not url.endswith(f"stq_{day}.pdf"):
                raise ValueError(url)
            data = fetch_pdf(url, size, ranges)
            if references is not None:
                assert hashlib.sha256(data).hexdigest() == references.at[day, "sha256"]
            capture(day, url, targets, data)
        meta = pd.read_csv(record, dtype={"day": str})
        compact = pd.read_csv(FOLDER/(day+".csv"))
        assert len(meta) == 1 and meta.at[0, "day"] == day
        assert compact.symbol.tolist() == targets and compact.page.gt(0).sum() == meta.at[0, "found"]
        provenance.append(meta)
    # Row counts are a local sanity check, not a census of all TSE listings.
    table = pd.concat(provenance, ignore_index=True).drop(columns="calendar_rows")
    table = table.sort_values("day").reset_index(drop=True)
    publish(table, FOLDER/PIN.name)
    if references is not None:
        pd.testing.assert_frame_equal(table, references.reset_index())
    print(len(table), "official reports", table.requested.sum(), "requested", table.found.sum(), "found", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--resume", action="store_true")
    cli.add_argument("--ranges", action="store_true", help="Request smaller verified byte ranges")
    opt = cli.parse_args()
    run(opt.out, opt.download, opt.resume, opt.ranges)
