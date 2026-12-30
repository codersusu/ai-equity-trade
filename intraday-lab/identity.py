"""Audit dated membership and price levels against SPY's annual reports.

Fund holdings are published after September 30 and used ONLY to measure data
quality. They are never used to repair, filter or choose a trade. Only the
mapped symbols and derived discrepancies are published, not the holdings.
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


def close_marks(year):
    # Restrict the reader to the filing-date regular session. This calculation
    # never uses a price to determine a ticker, or looks at trading outcomes.
    import pyarrow.parquet as pq

    start = pd.Timestamp(close_date(year) + " 09:30", tz="America/New_York").tz_convert("UTC")
    end = start + pd.Timedelta(minutes=390)
    df = pq.read_table(RAW/f"finn-{year}-09.parquet",
                       columns=["ticker","timestamp","open","high","low","close","volume"],
                       filters=[("timestamp",">=",start.to_pydatetime()),
                                ("timestamp","<",end.to_pydatetime())]).to_pandas()
    # Quarantine time keys with conflicting records. Exact repetitions count once.
    df = df.drop_duplicates()
    clean = ~df.duplicated(["ticker","timestamp"], keep=False)
    valid = (np.isfinite(df[["open","high","low","close","volume"]]).all(axis=1)
             & (df.low > 0) & (df.volume > 0) & df.open.between(df.low, df.high)
             & df.close.between(df.low, df.high))
    last = df.loc[clean & valid].sort_values("timestamp").drop_duplicates("ticker", keep="last")
    slots = (last.timestamp - start).dt.total_seconds() / 60
    if not slots.between(0,389).all() or slots.mod(1).ne(0).any():
        raise ValueError("Unexpected timestamp")
    return dict(zip(last.ticker, zip(slots.astype(int), last.close, strict=True), strict=True))


def audit(year):
    matched, missing, duplicates = match(year)
    quotes = close_marks(year)
    rows = []
    for key, (line, how, implied) in matched.items():
        name = key if not key.startswith("@") else ""
        seen = name in quotes
        slot, delta = (quotes[name][0], 1e4 * (quotes[name][1]/implied - 1)) if seen else ("", np.nan)
        rows.append(dict(date=close_date(year), line=line, method=how, symbol=name, observed=int(seen),
                         last_minute=slot, difference_bp=delta))
    for name in missing:
        rows.append(dict(date=close_date(year), line="", method="index_only", symbol=name,
                         observed="", last_minute="", difference_bp=np.nan))
    frame = pd.DataFrame(rows)
    gap = frame.difference_bp.dropna().abs()
    if not len(gap):
        raise ValueError(year, "No common coverage")
    summary = dict(date=close_date(year), stated_value_reconciled=True, duplicates=duplicates,
                   holdings=len(matched), members=len(universe(year)), manual=frame.method.eq("manual").sum(),
                   filing_only=frame.method.eq("filing_only").sum(), index_only=len(missing),
                   pairs=len(universe(year))-len(missing), observed=len(gap),
                   at_1559=frame.last_minute.eq(389).sum(), median_abs_bp=gap.median(),
                   p95_abs_bp=gap.quantile(.95), above_1pct=gap.gt(100).sum(), max_abs_bp=gap.max())
    return summary, rows


def run(offline=True, verified_archive=False):
    for source in ["identity_inputs.csv"] + ([] if verified_archive else ["archive_inputs.csv"]):
        with open(source, encoding="utf-8") as file:
            for rec in csv.DictReader(file):
                if rec["used_for"] in ("identity","membership") or rec["file"].endswith("-09.parquet"):
                    fetch(rec, offline)
    summary, details = [], []
    for year in YEARS:
        record, rows = audit(year)
        summary.append(record)
        details.extend(rows)
    DEST.mkdir(parents=True, exist_ok=True)
    for name, records in (("summary",summary), ("issues",details)):
        pd.DataFrame(records).to_csv(DEST/f"{name}.csv", index=False, float_format="%.10g")
    print("Reconciled the SPY annual-report totals and recorded five independent data checks.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--offline", action="store_true")
    cli.add_argument("--verified-archive", action="store_true", help="skip already verified archive files")
    run(**vars(cli.parse_args()))
