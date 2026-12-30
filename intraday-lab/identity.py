"""Audit dated membership and price levels against SPY's annual reports.

Fund holdings are published after September 30 and used ONLY to measure data
quality. They are never used to repair, filter or choose a trade. No security
identifier, price or position from the source reports is republished here.
"""
import argparse
import csv
from datetime import date, timedelta
from html import unescape
from pathlib import Path
import re
import unicodedata

import numpy as np
import pandas as pd

from sources import RAW, fetch

YEARS = range(2015, 2020)
DEST = Path("results/identity")


def tables(path):
    def plain(cell):
        return " ".join(unescape(re.sub("<[^>]+>", "", cell)).split())
    data = path.read_text(encoding="ascii")
    for body in re.findall(r"<table\b[^>]*>(.*?)</table>", data, re.I | re.S):
        cells = []
        for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", body, re.I | re.S):
            fields = [plain(x) for x in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.I | re.S)]
            clean = [x for x in fields if x and x != "$"]
            if clean:
                cells.append(clean)
        if cells and cells[0] == ["Common Stocks", "Shares", "Value"]:
            yield cells[1:]


def portfolio(year):
    data = []
    total = None
    def number(x):
        return int(x.replace(",", ""))
    for rows in tables(RAW/f"spy_{year}-09-30.html"):
        for row in rows:
            if row[0].lower().startswith("total common stocks"):
                total = number(row[-1])
                break
            if len(row) != 3:
                raise ValueError(year, "Inspect filing row", row)
            label = re.sub(r"\([a-z]\)", "", row[0]).strip()
            data.append((label, number(row[1]), number(row[2])))
    original = len(data)
    # Three exact repeated name, share-count and valuation triplets in
    # the 2019 HTML. De-duplicate only exact tuples. Fail closed if the
    # stated common-stock total or the issue uniqueness check still fails.
    data = list(dict.fromkeys(data))
    if (total is None or total != sum(x[2] for x in data) or not 490 <= len(data) <= 520
            or len({x[0] for x in data}) != len(data)):
        raise ValueError(year, len(data), total, "Statement total not reconciled")
    return data, original - len(data)


def close_date(year):
    day = date(year, 9, 30)
    while day.weekday() > 4:
        day -= timedelta(days=1)
    return day.isoformat()


def universe(year):
    when = close_date(year)
    with (RAW/"sp500-intervals.csv").open(encoding="utf-8") as f:
        names = {q["ticker"]:q["company"] for q in csv.DictReader(f)
                 if q["start_date"] <= when < (q["end_date"] or "9999")}
    with (RAW/"sp500-changes.csv").open(encoding="utf-8") as f:
        latest = max((q for q in csv.DictReader(f) if q["date"] <= when), key=lambda x:x["date"])
    if set(latest["tickers"].split(",")) != set(names):
        raise ValueError(year, "Historical membership mismatch")
    return names


def normalize(name):
    """Keep class/series markers. Strip punctuation, legal suffixes and notes."""
    s = unicodedata.normalize("NFKD", name).encode("ascii","ignore").decode().lower()
    s = re.sub(r"\b(incorporated|corporation|corp|inc|limited|ltd|plc|co|company|the|reit)\b", "", s)
    return re.sub("[^a-z0-9]", "", s)


def match(year):
    from collections import Counter, defaultdict

    def base(text):
        return re.sub(r"class[abc]$", "", normalize(text))

    holdings, duplicates = portfolio(year)
    names = universe(year)
    aliases = {}
    with open("identity_names.csv", encoding="utf-8") as file:
        for record in csv.DictReader(file):
            key = record["filing_name_key"], record["year"]
            if key in aliases:
                raise ValueError(f"Duplicated issuer alias {key}")
            aliases[key] = record["ticker"]
    index = defaultdict(list)
    for symbol, company in names.items():
        index[base(company)].append(symbol)
    freq = Counter(base(name) for name, _, _ in holdings)
    matched = {}
    for line, (company, qty, value) in enumerate(holdings, start=1):
        key = base(company)
        label = normalize(company)
        if freq[key] == 1 and len(index[key]) == 1:
            ticker = index[key][0]
            how = "unique_name"
        else:
            yr = str(year) if (label, str(year)) in aliases else "any"
            ticker = aliases[label, yr]
            how = "manual" if ticker else "filing_only"
        if ticker and ticker not in names:
            raise ValueError(year, label, ticker, "outside membership")
        if ticker and ticker in matched:
            raise ValueError(year, label, ticker, "non-unique assignment")
        matched[ticker or "@" + label] = (line, how, value/qty)
    return matched, sorted(set(names)-set(matched)), duplicates
