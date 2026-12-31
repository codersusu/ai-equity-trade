"""Verify coded official index notices and actual release dates.

Use --fetch to audit the original sources (PDF checks use pdftotext).
The checks for date/wording/ticker occurrences assist manual review. They
cannot substitute for reading the specific actions in each announcement.
"""
import argparse
import calendar as civil
import hashlib
from html import unescape
import re
import subprocess
import time
import unicodedata

import pandas as pd

from inputs import CACHE, HOME, PARENT, read_url
from market import sessions

NY = sessions("2014-12-01", "2026-04-15").dates
MONTHS = {n[:3].lower(): i for i, n in enumerate(civil.month_name) if n}
DATE = re.compile(r"\b("+"|".join(MONTHS)+r")[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?"
                  r"(?:,?\s+(20\d{2}))?\b", re.I)


def as_text(raw):
    if raw.startswith(b"%PDF"):
        value = subprocess.run(["pdftotext", "-layout", "-", "-"], input=raw,
                               capture_output=True, check=True).stdout.decode(errors="replace")
    else:
        body = raw.decode("utf-8", errors="replace")
        body = re.sub(r"<(script|style|svg)\b[^>]*>.*?</\1\s*>", " ", body, flags=re.S | re.I)
        value = unescape(re.sub(r"<[^>]*>", " ", body))
    return " ".join(unicodedata.normalize("NFKC", value).split())


def bls_code(raw, day):
    text = as_text(raw)
    match = re.search(r"embargoed.{0,140}?8:30\s*a\.?m\.?.{0,95}?"
                      r"([a-z]+\.?\s+\d{1,2},?\s+20\d{2})", text, re.I)
    if not match or pd.Timestamp(match[1]) != pd.Timestamp(day):
        raise ValueError(f"{day} embargo missing or changed")
    return hashlib.sha256(match[0].lower().encode()).hexdigest()


def routes():
    marks = pd.read_csv(HOME/"index_routes.csv", keep_default_na=False)
    sample = pd.read_csv(HOME/"index_inputs.csv", keep_default_na=False).query('status=="in_scope"')
    joint = sample.merge(marks, on=["source_row", "side", "symbol"], validate="1:1")
    assert len(sample) == len(joint) == len(marks)
    assert joint.mention.between(1, joint.mentions).all()
    assert joint.loc[joint.route.eq("not_stated"), "side"].eq("add").all()
    assert joint.route.eq("not_stated").equals(joint.evidence.eq("unmentioned"))
    assert set(joint.route) == {"not_stated", "mid400", "small600"}
    return joint


def check_route(text, r):
    """Re-locate the ticker and test table/constituent markers.

    Prose and negative evidence require reading the complete document.
    """
    markers = list(re.finditer(r"\b"+re.escape(r.symbol)+r"\b", text))
    assert len(markers) == r.mentions and 1 <= r.mention <= len(markers)
    start = markers[r.mention-1].start()
    before = text[max(0, start-96):start]
    code = {"mid400": r"MidCap\s*400", "small600": r"SmallCap\s*600"}
    if r.route != "not_stated":
        assert re.search(code[r.route], text, re.I)
    if r.evidence == "table":
        action = r"(?:Drop|Delet(?:ion|e)?|DEL|Removal|Remove)" if r.side == "add" else r"(?:Addition|Add)"
        assert re.search(code[r.route]+r"\s+(?:Index\s+)?"+action+r"\s+.{0,57}$", before, re.I)
    elif r.evidence == "member":
        assert r.side == "add" and re.search(code[r.route]+r"\s+constituent\s+.{0,57}$", before, re.I)
    else:
        assert r.evidence in {"prose", "unmentioned"}


def sp_code(raw, group):
    text = as_text(raw)
    dates = {(int(m[3] or 0), MONTHS[m[1].lower()], int(m[2])) for m in DATE.finditer(text)}
    if "500" not in text:
        raise ValueError("S&P 500 missing")
    for row in group.itertuples():
        day = pd.Timestamp(row.effective_open if row.wording == "open" else row.flow_date)
        pub = pd.Timestamp(row.published)
        if (pub.year, pub.month, pub.day) not in dates:
            raise ValueError(f"Unknown publication date {pub}")
        if (day.year, day.month, day.day) not in dates and (0, day.month, day.day) not in dates:
            raise ValueError(f"Unknown scheduled date {day}")
        if not re.search(r"\b"+re.escape(row.symbol)+r"\b", text):
            raise ValueError(f"Unknown symbol {row.symbol}")
        pattern = (r"prior to.{0,15}open|before.{0,15}open|at the open"
                   if row.wording == "open" else r"after.{0,15}close|following.{1,14}close")
        if not re.search(pattern, text, re.I):
            raise ValueError(f"Unknown wording for {row.symbol}")
        if hasattr(row, "evidence"):
            check_route(text, row)
    return hashlib.sha256(raw).hexdigest()


def calendar_checks():
    events = pd.read_csv(HOME/"index_inputs.csv", keep_default_na=False)
    sample = events[events.status == "in_scope"].copy()
    assert set(sample.side) == {"add", "drop"}
    assert not sample.duplicated(["symbol", "flow_date", "side"]).any()
    assert (sample.published < sample.flow_date).all()
    assert sample.source.str.startswith("https://").all()
    d = NY.get_indexer(pd.to_datetime(sample.flow_date))
    assert (d >= 0).all()
    assert (NY[d+1] == pd.to_datetime(sample.effective_open)).all()
    assert sample.groupby("source").published.nunique().max() == 1
    assert sample.groupby("source").sha256.nunique().max() == 1
    cpi = pd.read_csv(HOME/"bls_inputs.csv", dtype=str)
    assert cpi.groupby("series").date.nunique().to_dict() == {"cpi": 134, "empsit": 134}
    assert (cpi["release_et"] == "08:30").all()
    for r in cpi.itertuples():
        assert r.url.endswith(f"/{r.series}_{pd.Timestamp(r.date):%m%d%Y}.htm")
    fed = pd.read_csv(PARENT/"fomc.csv", dtype=str)
    fed = fed[(fed.date >= "2015-01-01") & (fed.date <= "2026-03-31")]
    assert fed.date.is_unique and pd.to_datetime(fed.date).isin(NY).all()
    return sample, cpi, fed


def remote_audit():
    rows = []
    ins, releases, _ = calendar_checks()
    for url, group in routes().groupby("source"):
        raw = read_url(url).getvalue()
        digest = sp_code(raw, group)
        rows.append(["sp", url, digest == group.sha256.iat[0], digest])
        time.sleep(.65)
    for row in releases.itertuples():
        raw = read_url(row.url).getvalue()
        digest = bls_code(raw, row.date)
        rows.append(["bls", row.url, digest == row.embargo_sha256, digest])
        time.sleep(.65)
    out = pd.DataFrame(rows, columns=["kind", "url", "same", "observed"])
    CACHE.mkdir(exist_ok=True, parents=True)
    out.to_csv(CACHE/"notice_recheck.csv", index=False)
    if not out.same.all():
        raise ValueError("Source revisions. Review .cache/notice_recheck.csv.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fetch", action="store_true", help="recheck all public notices")
    args = cli.parse_args()
    print([len(x) for x in calendar_checks()])
    if args.fetch:
        remote_audit()
