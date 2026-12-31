"""Checked public reference rates. Nonobservations cannot be used as quotes."""

import csv
import os
import re
import tempfile
from collections import defaultdict
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

from . import market_inputs as src
from .sources import CACHE, MB, digest, read_public, require

URLS = {
    "fed": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXJPUS&cosd=1990-12-01&coed=2011-12-31",
    "ecb": "https://data-api.ecb.europa.eu/service/data/EXR/D.JPY+USD.EUR.SP00.A?startPeriod=1999-01-01&endPeriod=2011-12-31&format=csvdata",
}
FIRST = {"fed": date(1990, 12, 3), "ecb": date(1999, 1, 4)}
LAST = date(2011, 12, 30)


def local(which, meta, fetch=False):
    """Both URLs include range, currency and series. Never follow a URL from a manifest."""
    sha, size = meta["sha256"], meta["bytes"]
    require(
        which in URLS
        and meta["url"] == URLS[which]
        and re.fullmatch(r"[a-f0-9]{64}", sha)
        and 0 < size <= 3 * MB,
        "unexpected rate source",
    )
    path = CACHE / "objects" / sha
    if fetch and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=CACHE) as folder:
            temp = Path(folder) / "rates"
            with temp.open("wb") as target:
                read_public(URLS[which], target, 3 * MB)
            require(digest(temp) == sha and temp.stat().st_size == size, "rate vintage changed")
            os.replace(temp, path)
    require(
        path.is_file()
        and not path.is_symlink()
        and path.stat().st_size == size
        and digest(path) == sha,
        "missing or altered rates, see README",
    )
    return path


def add(out, label, value, status, precision):
    require(re.fullmatch(r"\d{4}-\d\d-\d\d", label), "expected date")
    day = date.fromisoformat(label)
    require(day.weekday() < 5 and day not in out, "weekend or duplicate date")
    if status == "H":
        require(not value, "unexpected quote on blank date")
        out[day] = None
        return
    require(
        status == "A" and re.fullmatch(rf"\d{{1,4}}(?:\.\d{{1,{precision}}})?", value),
        "rate flag or precision",
    )
    amount = Fraction(value)
    require(amount > 0, "nonpositive exchange rate")
    out[day] = amount


def fed(lines):
    out = {}
    rows = csv.reader(lines)
    require(next(rows, None) == ["observation_date", "DEXJPUS"], "series must be yen per USD")
    for row in rows:
        require(len(row) == 2, "H.10 row length")
        day, val = row
        add(out, day, val, "A" if val else "H", 2)
    return out


def ecb(lines):
    units = {"JPY": 2, "USD": 4}
    quotes = {unit: {} for unit in units}
    rows = csv.DictReader(lines)
    required = {
        "KEY",
        "CURRENCY",
        "CURRENCY_DENOM",
        "FREQ",
        "EXR_TYPE",
        "EXR_SUFFIX",
        "OBS_VALUE",
        "TIME_PERIOD",
        "OBS_STATUS",
        "UNIT",
        "UNIT_MULT",
        "DECIMALS",
    }
    names = rows.fieldnames or []
    require(required.issubset(names) and len(set(names)) == len(names), "ECB fields")
    for row in rows:
        c = row["CURRENCY"]
        require(
            None not in row
            and None not in row.values()
            and c in units
            and c == row["UNIT"]
            and row["KEY"] == f"EXR.D.{c}.EUR.SP00.A"
            and row["CURRENCY_DENOM"] == "EUR"
            and row["FREQ"] == "D"
            and row["EXR_TYPE"] == "SP00"
            and row["EXR_SUFFIX"] == "A"
            and row["UNIT_MULT"] == "0"
            and row["DECIMALS"] == str(units[c]),
            "unexpected ECB definition",
        )
        add(quotes[c], row["TIME_PERIOD"], row["OBS_VALUE"], row["OBS_STATUS"], units[c])
    jpy, usd = quotes["JPY"], quotes["USD"]
    require(jpy.keys() == usd.keys(), "ECB series have different date labels")
    # Match the two legs on the same day. Never fill gaps separately.
    return {d: jpy[d] / usd[d] if jpy[d] and usd[d] else None for d in jpy}


def endpoints(rates, first, last):
    labels = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    require(
        first <= last and sorted(rates) == [d for d in labels if d.weekday() < 5],
        "incomplete calendar labels",
    )
    by_month = defaultdict(list)
    for day in sorted(rates):
        if rates[day] is not None:
            require(rates[day] > 0, "nonpositive reference rate")
            by_month[day.year * 100 + day.month].append(day)
    months = src.months(first.year * 100 + first.month, last.year * 100 + last.month)
    require(
        list(by_month) == months and all(len(ds) > 1 for ds in by_month.values()),
        "missing monthly observations",
    )
    return [{m: dates[pos] for m, dates in by_month.items()} for pos in (-1, -2)]
