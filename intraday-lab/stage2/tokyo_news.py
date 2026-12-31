"""Reconstruct Tokyo disclosure times and June lists. No price data.

Reads frozen public facts offline by default. --download checks the pinned
Japanese directory and two exchange tables (needs pdftotext -layout).
--live additionally checks the time-limited December HTML; dated metadata
are retained separately so expiration cannot change the event definition.
"""
import argparse
from datetime import datetime
import gzip
import hashlib
from html import unescape
import json
from pathlib import Path
import re
import subprocess
import time
import unicodedata

import pandas as pd

from inputs import CACHE, HOME, read_url
from scoring import publish

REVISION = "dcdc3d7ff3a9d7d4f6cdd52cd75a995c7f92aaea"
BASE = f"https://raw.githubusercontent.com/yukizi1113/tdnet/{REVISION}/tekigikaizi/"
OFFICIAL = "https://www.release.tdnet.info/inbs/"
JPX = "https://www.jpx.co.jp/english/markets/statistics-equities/misc/"
JUNE = {"turnover": JPX+"vk0khi000001t26l-att/202606.pdf",
        "capital": JPX+"vk0khi000001suua-att/202606_r.pdf"}
EXCLUDE = re.compile("訂正|修正|予想|補足|説明|正誤|取下|取消|撤回|遅延|延期|変更|追加|差替|再提出|開示に関|について")
FIELD = ["date", "symbol", "at", "file_id"]
FOLDER = CACHE/"tokyo"
SOURCE = HOME/"tokyo_sources.csv"


def disclosure(title):
    t = "".join(unicodedata.normalize("NFKC", title).split())
    return "決算短信" in t and not EXCLUDE.search(t)


def record(day, code, clock, file_id):
    return {"date": datetime.strptime(day, "%Y%m%d").date().isoformat(),
            "symbol": code+".T", "at": datetime.strptime(clock, "%H:%M").strftime("%H:%M"),
            "file_id": file_id}


def manifests(data, folder):
    j = json.loads(data)
    assert re.fullmatch(r"2026\d{4}(?:_Part\d+)?", folder)
    assert j["folder"] == folder and j["date"] == folder[:8]
    assert j["root"] == f"tekigikaizi/{folder}/"
    selected = []
    for row in j["items"]:
        if not disclosure(row["title"]):
            continue
        assert re.fullmatch("[0-9][0-9A-Z]{3}", row["ticker"])
        assert re.fullmatch("[0-9]{18}", row["file_id"])
        assert row["source_url"] == OFFICIAL+row["file_id"]+".pdf"
        selected.append(record(j["date"], row["ticker"], row["time"], row["file_id"]))
    return len(j["items"]), selected


def official(data, day, page):
    """Read domestic and other notices alike. Check the original pager."""
    text = data.decode("utf-8")
    dt = datetime.strptime(day, "%Y%m%d")
    d = dt.strftime("%Y年%m月%d日")
    assert f'<div id="kaiji-date-1">{d}</div>' in text
    pager = re.search(r'<div class="kaijiSum">([\d,]+)～([\d,]+)件.*?全([\d,]+)件', text)
    start, stop, total = [int(s.replace(",", "")) for s in pager.groups()]
    assert start == (page-1)*100+1 and stop == min(page*100, total)
    chosen = []
    found = 0
    for part in re.findall(r"<tr\b[^>]*>(.*?)</tr>", text, flags=re.DOTALL):
        if 'kjTime"' not in part:
            continue
        found += 1
        tag = re.search(r'kjTitle"[^>]*>(.+?)</td>', part).group(1)
        title = unescape(re.sub(r"<[^>]*>", "", tag.split("<BR>")[0]))
        if not disclosure(title):
            continue
        code = re.search(r'kjCode"[^>]*>(.*?)</td>', part).group(1).strip()
        if not re.fullmatch(r"[0-9][0-9A-Z]{3}0", code):
            continue
        clock = re.search(r'kjTime"[^>]*>(.*?)</td>', part).group(1).strip()
        doc = re.search(r'href="([0-9]{18})\.pdf"', tag)
        if doc:
            issuer = re.search(r'kjName"[^>]*>(.*?)</td>', part).group(1).strip()
            place = re.search(r'kjPlace"[^>]*>(.*?)</td>', part).group(1).strip()
            # Keep the displayed market marker, never infer domestic status
            # using a later listing or an absent prefix.
            tag = re.match(r"^([PRG])-", unicodedata.normalize("NFKC", issuer))
            chosen.append(dict(**record(day, code[:4], clock, doc[1]),
                               venue=place, prefix=tag[1] if tag else "other"))
    assert found == stop-start+1
    return total, found, chosen


def monthly(pdf, group):
    txt = subprocess.run(["pdftotext", "-layout", "-", "-"], input=pdf,
                         stdout=subprocess.PIPE, check=True).stdout.decode()
    lines = re.findall(r"^\s*(\d{1,2})\s+([0-9][0-9A-Z]{3})\s", txt, re.M)
    assert [int(r) for r, _ in lines] == list(range(1, 51))*3
    assert len(set(sym for _, sym in lines)) == 150
    return [dict(group=group, market=("Prime", "Standard", "Growth")[i//50],
                 position=int(r), symbol=sym+".T") for i, (r, sym) in enumerate(lines)]


def collect(inputs, *, dest=FOLDER, live=True):
    """Iterable of (group, id, actual URL, bytes) for serial reproduction."""
    sources, events, listing, exchange = [], [], [], []
    total, errors = {}, []
    for group, key, url, data in inputs:
        n = None
        if group == "manifest":
            assert url == BASE+key+"/manifest.json"
            n, rows = manifests(data, key)
            events.extend(rows)
        elif group == "june":
            assert url == JUNE[key]
            rows = monthly(data, key)
            n = len(rows)
            listing.extend(rows)
        elif group == "official":
            assert url == OFFICIAL+f"I_list_{key[9:]}_{key[:8]}.html"
            m, n, rows = official(data, key[:8], int(key[9:]))
            if m != total.setdefault(key[:8], m):
                errors.append(key)
            exchange.extend(rows)
        else:
            raise ValueError(group)
        sources.append(dict(group=group, key=key, url=url, bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                            records=n, selected=len(rows)))
    assert not errors, errors
    s = pd.DataFrame(sources)
    assert not s.duplicated(["group", "key"]).any()
    publish(s, dest/SOURCE.name)

    def save(rows, name, extra=()):
        f = pd.DataFrame(rows, columns=FIELD+list(extra))
        assert not f.duplicated("file_id").any()
        publish(f.sort_values(FIELD), dest/name)

    save(events, "tokyo_receipts.csv.gz")
    publish(pd.DataFrame(listing), dest/"tokyo_lists.csv")
    if live:
        for date, n in total.items():
            assert s.loc[s.group.eq("official") & s.key.str.startswith(date), "records"].sum() == n
        save(exchange, "tokyo_december.csv.gz", ("venue", "prefix"))
    return s


def reload(live):
    for row in pd.read_csv(SOURCE, dtype=str).itertuples(index=False):
        if row.group == "official" and not live:
            continue
        data = read_url(row.url, int(row.bytes)).getvalue()
        if hashlib.sha256(data).hexdigest() != row.sha256:
            raise ValueError(f"{row.url} changed")
        yield row.group, row.key, row.url, data
        time.sleep(2 if row.group == "official" else .8)


def compare():
    receipt, live = (pd.read_csv(HOME/name, dtype=str) for name in
                     ("tokyo_receipts.csv.gz", "tokyo_december.csv.gz"))
    s = pd.read_csv(SOURCE, dtype=str)
    dates = s.loc[s.group.eq("official"), "key"].str[:8].unique()
    observed = receipt.date.str.replace("-", "").isin(dates)
    return receipt.loc[observed].merge(live, on=FIELD, how="outer", indicator=True, validate="one_to_one")


def check():
    s = pd.read_csv(SOURCE, dtype=str)
    assert s.sha256.str.fullmatch("[0-9a-f]{64}").all()
    assert not s.duplicated(["group", "key"]).any()
    for name, group in zip(("tokyo_lists.csv", "tokyo_receipts.csv.gz", "tokyo_december.csv.gz"),
                           ("june", "manifest", "official")):
        x = pd.read_csv(HOME/name, dtype=str)
        assert len(x) == s.loc[s.group.eq(group), "selected"].astype(int).sum()
        assert x.symbol.str.fullmatch(r"[0-9][0-9A-Z]{3}\.T").all()
        if group == "june":
            assert x.symbol.nunique() == 206 and x.groupby(["group", "market"]).size().eq(50).all()
        else:
            assert x.file_id.str.fullmatch(r"[0-9]{18}").all() and x.file_id.is_unique
            pd.to_datetime(x.date+" "+x["at"], format="%Y-%m-%d %H:%M")
    assert s.groupby("group").size().to_dict() == {"june": 2, "manifest": 80, "official": 51}
    assert s.loc[s.group.eq("official"), "key"].str[:8].nunique() == 18
    j = compare()._merge.value_counts().to_dict()
    assert j == {"left_only": 0, "both": 240, "right_only": 67}
    print("December TDnet joins", j, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--live", action="store_true", help="time-limited official archive, requires --download")
    args = parser.parse_args()
    if args.live and not args.download:
        parser.error("--live needs --download")
    if args.download:
        restored = collect(reload(args.live), live=args.live)
        original = pd.read_csv(SOURCE)
        if not args.live:
            original = original.loc[original.group.ne("official")].reset_index(drop=True)
        pd.testing.assert_frame_equal(original, restored)
        for name in ["tokyo_lists.csv", "tokyo_receipts.csv.gz"]+(["tokyo_december.csv.gz"] if args.live else []):
            read = gzip.open if name.endswith(".gz") else open
            with read(HOME/name, "rb") as a, read(FOLDER/name, "rb") as b:
                assert a.read() == b.read()
    check()


if __name__ == "__main__":
    main()
