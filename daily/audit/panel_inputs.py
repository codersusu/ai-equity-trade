"""Narrow historical coverage probe. The public settlement disclosures arrive late."""

import csv
import json
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal as D
from zipfile import ZipFile

from . import (
    cadence,
    etf_observations,
    filings,
    funding_inputs,
    identity,
    settlement,
    sources,
)
from .reading_inputs import checked
from .sources import CACHE, MB, REFERENCE, ROOT, require

PLAN = ROOT / "spec/panel_coverage.json"
REPORT = ROOT / "evidence/panel_coverage.json"
N = 60
MINIMUM = 55
QUARTERS = ("2019_q4", *etf_observations.QUARTERS)
FIRST = "2019-12-31"
FUNDS = ("spy", "voo", "vti")
PRIMARY = (
    "cal_XNYS",
    "midas_2019q4",
    *(f"nport_{k}_{FIRST}{suffix}" for k in FUNDS for suffix in ("", "_index")),
)


def files(fetch=False):
    """Reuse fixed inputs only. No latest security directory or price endpoint."""
    plan = json.loads(PLAN.read_bytes())
    require(
        tuple(plan["quarters"]) == QUARTERS
        and plan["window"] == N
        and plan["min_positive"] == MINIMUM,
        "unexpected coverage plan",
    )
    primary = json.loads(REFERENCE.read_bytes())["sources"]
    cns = json.loads(funding_inputs.REPORT.read_bytes())
    etf = json.loads(etf_observations.REPORT.read_bytes())
    urls = funding_inputs.cns_urls()
    parts = {
        k: u
        for k, u in urls.items()
        if "201910a" <= k <= "202104a" or k in ("201901a", "201904a", "201907a")
    }
    existing, _ = funding_inputs.previous()
    common = (*PRIMARY, *(existing[k] for k in parts if k in existing))
    pinned = {"primary_sha256": {}, "settlement_hashes": {}, "midas_hashes": {}}
    paths, archives, mid = {}, {}, {}
    for key in common:
        meta = primary[key]
        require(meta["url"] == sources.URLS[key], "wrong common source")
        if fetch and not (CACHE / "objects" / meta["sha256"]).exists():
            require(
                sources.fetch(key, CACHE)["sha256"] == meta["sha256"], "different common version"
            )
        paths[key] = checked(meta, 32 * MB)
        pinned["primary_sha256"][key] = meta["sha256"]
    mid["2019_q4"] = paths["midas_2019q4"]
    for part, url in parts.items():
        if part in existing:
            key = existing[part]
            require(
                primary[key]["url"] == url and primary[key]["sha256"] == cns["primary_sha256"][key],
                "different common settlement version",
            )
            archives[part] = paths[key]
        else:
            meta = cns["sources"][part]
            require(meta["url"] == url, "wrong settlement reference")
            archives[part] = checked(meta, 32 * MB, fetch)
            pinned["settlement_hashes"][part] = meta["sha256"]
    for q in QUARTERS[1:]:
        meta = etf["sources"][q]
        require(meta["url"] == etf_observations.BASE + q + ".zip", "wrong quarterly activity file")
        mid[q] = checked(meta, 50 * MB, fetch)
        pinned["midas_hashes"][q] = meta["sha256"]
    require(len(archives) == 40 and len(mid) == 6, "unexpected input period")
    sessions, _ = cadence.read_calendar(paths["cal_XNYS"])
    return pinned, sessions, paths, archives, mid


def window(calendar, q):
    y = int(q[:4])
    month = 3 * int(q[-1])
    by_month = {(t.year, t.month): t for t in calendar}
    end = by_month[y, month]
    stop = calendar.index(end) + 1
    days = calendar[stop - N : stop]
    early = by_month[y - 1, month]
    recent = by_month[y, month - 1]
    require(
        len(days) == N
        and early < days[0]
        and recent in days
        and all(d.year == y and (d.month - 1) // 3 + 1 == int(q[-1]) for d in days),
        "calendar window outside matching activity file",
    )
    return days, early, recent


def active_symbols(rows, days):
    require(next(rows) == identity.HEADER, "changed stock headers")
    wanted = {x.strftime("%Y%m%d"): x for x in days}
    active = defaultdict(set)
    duplicate = set()
    seen = set()
    for r in rows:
        if r[0] not in wanted or r[1] != "Stock":
            continue
        require(
            len(r) == len(identity.HEADER) and r[2] and r[2].strip() == r[2], "malformed symbol"
        )
        key = (r[0], r[2])
        if key in seen:
            duplicate.add(r[2])
        seen.add(key)
        values = [float(r[10]), float(r[16])]
        require(all(v.is_integer() and v >= 0 for v in values), "invalid count of transactions")
        if any(values):
            active[r[2]].add(wanted[r[0]])
    current = {t: v for t, v in active.items() if days[-1] in v}
    panel = {t: v for t, v in current.items() if len(v) >= MINIMUM}
    return (
        panel,
        duplicate,
        {
            "distinct_active_any_day": len(active),
            "positive_final_day": len(current),
            "active_55_with_final_day": len(panel),
            "of_these_duplicate_stock_day": len(set(panel) & duplicate),
        },
    )


def activity(path, q, days):
    inner = q[-2:] + "_" + q[:4] + "_all.csv"
    return active_symbols(csv.reader(filings.read_member(path, inner, 128 * MB)), days)


def cns_rows(stream, part, calendar, targets):
    """Check totals for the full input but extract only the observation dates."""
    first, last = settlement.span(part)
    require(stream.readline().strip() == settlement.HEADER, "bad CNS header")
    dates = {}
    total = 0
    number = 0
    trailer = []
    end = False
    for line in stream:
        raw = line.rstrip(b"\r\n")
        if raw in (b"", b"\x1a"):
            end = True
            continue
        require(not end, "extra rows after EOF")
        if raw.startswith(b"Trailer "):
            trailer.append(raw.strip())
            continue
        require(not trailer, "record after trailer")
        stamp, identifier, symbol, qty, _, price = raw.split(b"|")
        if stamp not in dates:
            d = date.fromisoformat(stamp.decode("ascii"))
            i = bisect_left(calendar, d)
            require(
                first <= d <= last and d.weekday() < 5 and 0 < i < len(calendar), "invalid date"
            )
            dates[stamp] = calendar[i - 1]
        number += 1
        require(qty.isdigit(), "invalid share quantity")
        total += int(qty)
        day = dates[stamp]
        if day not in targets:
            continue
        px = None if price == b"." else D(price.decode("ascii"))
        require(px is None or px.is_finite(), "non-finite settlement price")
        yield (
            day,
            identifier.decode("latin-1"),
            symbol.decode("latin-1"),
            px if px is not None and px > 0 else None,
        )
    require(
        number
        and trailer
        == [
            f"Trailer record count {number}".encode(),
            f"Trailer total quantity of shares {total}".encode(),
        ],
        "invalid archive totals",
    )


def relevant(archives, calendar, days):
    """A date can only map to a session between its close and the next trading date."""
    periods = set()
    for d in days:
        i = bisect_left(calendar, d)
        require(calendar[i] == d and i + 1 < len(calendar), "insufficient clock")
        after = calendar[i + 1]
        for part in archives:
            first, last = settlement.span(part)
            if d < last and first <= after:
                periods.add(part)
    for part in sorted(periods):
        member = f"cnsfails{part}.txt"
        with ZipFile(archives[part]) as z:
            require(
                z.namelist() == [member] and z.getinfo(member).file_size < 24 * MB,
                "invalid SEC file",
            )
            with z.open(member) as f:
                yield from cns_rows(f, part, calendar, days)


def records(items, panel):
    dates = set()
    priced = defaultdict(set)
    ids = defaultdict(set)
    names = defaultdict(set)
    counts = Counter()
    for d, key, ticker, price in items:
        dates.add(d)
        if ticker:
            names[key].add(ticker)
        if ticker in panel:
            counts[ticker, d] += 1
            ids[ticker].add(key)
            if price is not None:
                priced[ticker].add(d)
    return dates, priced, ids, names, {k for (k, _), n in counts.items() if n > 1}
