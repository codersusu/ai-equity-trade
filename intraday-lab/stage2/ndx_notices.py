"""Verify the manually read annual Nasdaq-100 notices, not a component history.

The release body, including historical tickers and all listed share classes,
is the input. Render time and migration timestamps are not announcement dates.
Use --fetch to compare both the HTML and PDF to the released interpretation.
"""
import argparse
import hashlib
import re
import time

import pandas as pd

from inputs import CACHE, HOME, read_url
from market import sessions
from notices import as_text

FOLDER = CACHE/"ndx"
PIN = HOME/"ndx_notices.csv"
YEARS = list(range(2012, 2027))
CAL = sessions("2012-01-03", "2026-12-22")
BASE = "https://ir.nasdaq.com"


def releases():
    table = pd.read_csv(PIN, parse_dates=["published", "flow", "effective"], keep_default_na=False)
    assert table.year.tolist() == YEARS
    data = []
    for r in table.itertuples():
        assert r.year == r.effective.year == r.flow.year == r.published.year
        assert r.effective.month == r.published.month == 12
        assert r.published < r.flow < r.effective and r.effective.dayofweek == 0
        assert CAL.dates[CAL.dates.get_loc(r.effective)-1] == r.flow
        assert r.html.startswith(BASE+"/news-releases/news-release-details/")
        assert re.fullmatch(re.escape(BASE)+r"/(?:static-files/[0-9a-f-]+|node/\d+/pdf)", r.pdf)
        for key in ["html_sha256", "pdf_sha256"]:
            assert re.fullmatch("[0-9a-f]{64}", getattr(r, key))
        for side in ["add", "drop"]:
            for name in getattr(r, side).split("|"):
                assert re.fullmatch("[A-Z]{1,5}", name)
                data.append(dict(year=r.year, side=side, symbol=name, published=r.published,
                                 flow=r.flow, effective=r.effective))
    z = pd.DataFrame(data)
    assert not z.duplicated(["year", "symbol"]).any()
    assert z.groupby("year").side.nunique().eq(2).all()
    return z


def terms(raw):
    """Match the two lists separately, including 'also be added/removed' and X/Y."""
    body = re.sub(r"\s+", "", as_text(raw)).replace("–", "-")
    start = re.search(r"priortomarketopenonMonday,December(\d+),(\d{4})", body, re.I)
    if not start:
        raise ValueError("No effective open in this document")
    years = int(start[2])
    effective = pd.Timestamp(years, 12, int(start[1]))
    n = re.findall(r"Dec(?:ember|\.)?0?(\d+),"+str(years), body[:start.start()])
    if len(set(n)) > 1:
        raise ValueError("Multiple publication dates")
    published = pd.Timestamp(years, 12, int(n[0])) if n else None
    content = body[start.end():]
    before, after = re.split("willberemovedfromtheIndex:", content, flags=re.I, maxsplit=1)
    assert "willbeaddedtotheindex:" in before.lower()
    after = re.split(r"AboutNasdaq|InformationForinformation|Foradditionalinformation|AboutTheNasdaq",
                     after, maxsplit=1, flags=re.I)[0]

    def names(s):
        items = re.findall(r"\((?:(?i:Nasdaq):)?([A-Z]{1,5}(?:/[A-Z]{1,5})?)\)", s)
        return "|".join(n for item in items if item not in ("NDAQ", "QQQ", "NDX", "ETF")
                        for n in item.split("/"))

    return published, effective, names(before), names(after)


def fetch(strict=False):
    FOLDER.mkdir(parents=True, exist_ok=True)
    records = pd.read_csv(PIN, parse_dates=["published", "effective"])
    for row in records.itertuples():
        for key in ("html", "pdf"):
            url = getattr(row, key)
            raw = read_url(url).read()
            digest = hashlib.sha256(raw).hexdigest()
            if digest != getattr(row, key+"_sha256"):
                print("Changed source bytes", url, digest)
                if strict:
                    raise ValueError(url)
            assert raw.startswith(b"%PDF") == (key == "pdf")
            date, effective, adds, drops = terms(raw)
            assert date == row.published or (key == "pdf" and row.year == 2014 and date is None)
            assert (effective, adds, drops) == (row.effective, row.add, row.drop), url
            if key == "html":
                assert row.pdf.removeprefix(BASE).encode() in raw
            (FOLDER/f"{row.year}-{digest}.{key}").write_bytes(raw)
            time.sleep(.8)
        print("Read both Nasdaq notices", row.year, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fetch", action="store_true")
    cli.add_argument("--exact", action="store_true", help="require an exact byte-for-byte repeat download")
    args = cli.parse_args()
    print("Validated annual notice table:", len(releases()), "security changes")
    if args.fetch or args.exact:
        fetch(args.exact)
