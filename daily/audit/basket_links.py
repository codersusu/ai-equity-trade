"""Retrospective links for small order diagnostics. None establishes a tradable identity."""

import csv
import json
from bisect import bisect_right
from collections import defaultdict
from datetime import date
from fractions import Fraction as F
from typing import NamedTuple

from . import (
    basket_budget,
    cadence,
    etf_observations,
    filings,
    funding_inputs,
    identity,
    momentum_holdings,
    panel_inputs,
    settlement,
    sources,
    valuation,
)
from .reading_inputs import checked
from .sources import CACHE, MB, MOMENTUM_REPORTS, REFERENCE, ROOT, require

PLAN = ROOT / "spec/basket_activity.json"
REPORT = ROOT / "evidence/basket_activity.json"
N = 30
TRAIL = 20


class Mark(NamedTuple):
    cusip: str | None
    price: F


class Link(NamedTuple):
    reason: str
    symbol: str | None = None
    end_agrees: bool = False


def marks(equity, root):
    """The filing-local tie-break is not an issuer or symbol crosswalk."""
    ids = {}
    for row in root.findall(".//{*}invstOrSec"):
        if row.findtext("{*}assetCat") != "EC" or row.findtext("{*}payoffProfile") != "Long":
            continue
        tag = row.find("{*}identifiers/{*}isin")
        if tag is None:
            tag = row.find("{*}identifiers/{*}other")
        require(tag is not None and tag.get("value") not in ids, "missing or repeated row key")
        ids[tag.get("value")] = row.findtext("{*}cusip")
    require(ids.keys() == equity.keys() and len(equity) >= N, "different filing keys")
    order = sorted(equity, key=lambda k: (-equity[k][1], k))
    return [Mark(ids[k], F(equity[k][1]) / equity[k][0]) for k in order[:N]]


def quarter(day):
    return f"{day.year}_q{1 + (day.month - 1) // 3}"


def window(calendar, stamp):
    stop = bisect_right(calendar, stamp)
    require(TRAIL <= stop < len(calendar), "clock out of bounds")
    days = tuple(calendar[stop - TRAIL : stop])
    return days if all(quarter(t) in panel_inputs.QUARTERS for t in days) else ()


def inputs(fetch=False):
    previous = json.loads(REFERENCE.read_bytes())["sources"]
    cns = json.loads(funding_inputs.REPORT.read_bytes())
    etf = json.loads(etf_observations.REPORT.read_bytes())
    booked, hashes = basket_budget.inputs(fetch)
    pinned = {"primary_sha256": hashes, "midas_hashes": {}, "settlement_hashes": {}}

    def primary(key):
        meta = previous[key]
        require(sources.URLS[key] == meta["url"], "wrong primary source")
        sha = hashes[key] = meta["sha256"]
        if fetch and not (CACHE / "objects" / sha).exists():
            require(sources.fetch(key, CACHE)["sha256"] == sha, "different common source")
        return checked(meta, 40 * MB)

    calendar, _ = cadence.read_calendar(primary("cal_XNYS"))
    windows = {}
    books = {}
    for key, prices in booked.items():
        name = "momentum_" + key
        paths = {k: primary(k) for k in (name, name + "_index")}
        _, (equity, _, root, _) = momentum_holdings.read(paths, key, MOMENTUM_REPORTS[key])
        books[key] = marks(equity, root)
        require([m.price for m in books[key]] == prices[:N], "changed mark order")
        windows[key] = window(calendar, date.fromisoformat(key.split("_")[1]))
    days = set().union(*windows.values())
    midas = {}
    for q in sorted({quarter(t) for t in days}):
        if q == "2019_q4":
            midas[q] = primary("midas_2019q4")
        else:
            meta = etf["sources"][q]
            require(meta["url"] == etf_observations.BASE + q + ".zip", "wrong activity file")
            pinned["midas_hashes"][q] = meta["sha256"]
            midas[q] = checked(meta, 50 * MB, fetch)
    archives = {}
    spans = [(t, calendar[bisect_right(calendar, t)]) for t in days]
    old, _ = funding_inputs.previous()
    for part, url in funding_inputs.cns_urls().items():
        if not "201910a" <= part <= "202104a":
            continue
        first, last = settlement.span(part)
        if not any(t < last and first <= u for t, u in spans):
            continue
        if part in old:
            key = old[part]
            archives[part] = primary(key)
            require(hashes[key] == cns["primary_sha256"][key], "different price source")
        else:
            meta = cns["sources"][part]
            require(meta["url"] == url, "wrong settlement window")
            pinned["settlement_hashes"][part] = meta["sha256"]
            archives[part] = checked(meta, 32 * MB, fetch)
    return pinned, books, windows, days, calendar, archives, midas


def links(books, windows, records):
    """Compress the public settlement rows before applying the window-specific exclusions."""
    needed = {m.cusip for book in books.values() for m in book if valuation.valid_key(m.cusip)}
    names = defaultdict(set)
    ids = defaultdict(set)
    observations = defaultdict(list)
    for day, identifier, symbol, px in records:
        ids[day, symbol].add(identifier)
        if identifier in needed:
            names[day, identifier].add(symbol)
            observations[day, identifier].append(px)

    def match(mark, days):
        if not days:
            return Link("outside_calendar")
        k = mark.cusip
        if not valuation.valid_key(k):
            return Link("no_form_key")
        syms = set().union(*(names.get((t, k), ()) for t in days))
        if not syms:
            return Link("absent")
        if len(syms) != 1 or not next(iter(syms)).strip():
            return Link("ambiguous_symbol")
        symbol = next(iter(syms))
        if any(len(observations.get((t, k), ())) > 1 for t in days):
            return Link("repeated_key_day")
        if set().union(*(ids.get((t, symbol), ()) for t in days)) != {k}:
            return Link("competing_identifiers")
        px = observations.get((days[-1], k), (None,))[0]
        if px is not None and abs(F(px) - mark.price) > F(1, 100):
            return Link("price_disagrees")
        return Link("linked", symbol, px is not None)

    return {k: [match(m, windows[k]) for m in vs] for k, vs in books.items()}


def activity(midas, days, symbols):
    result = defaultdict(list)
    clock = {t.strftime("%Y%m%d"): t for t in days}
    for q, path in midas.items():
        rows = filings.read_member(path, q[5:] + "_" + q[:4] + "_all.csv", 128 * MB)
        header = next(rows).rstrip("\r\n").split(",")
        require(header == identity.HEADER, "changed stock headers")
        chosen = (line for line in rows if line.split(",", 3)[2] in symbols)
        for row in csv.DictReader(chosen, fieldnames=header):
            if row["Date"] not in clock or row["Security"] != "Stock":
                continue
            t = clock[row["Date"]]
            require(quarter(t) == q and None not in row, "wrong activity quarter")
            result[t, row["Ticker"]].append(etf_observations.activity_row(row))
    return result


def joined(link, days, values):
    if not link.symbol:
        return link.reason, None
    rows = [values.get((t, link.symbol), ()) for t in days]
    if any(not row for row in rows):
        return "absent_stock_day", None
    if any(len(row) != 1 for row in rows):
        return "multiple_stock_rows", None
    if any(row[0] is None or row[0][-1] <= 0 for row in rows):
        return "incomplete_volume", None
    require(len(rows) == TRAIL, "different activity window")
    return "complete", tuple(map(sum, zip(*(r[0] for r in rows), strict=True)))
