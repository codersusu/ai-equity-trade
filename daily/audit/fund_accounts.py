"""SPY annual schedules versus N-PORT and sponsor accounting. No return or security selection."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from collections import Counter
from datetime import date
from decimal import ROUND_CEILING, Decimal
from math import ceil
from xml.etree import ElementTree

from lxml import html

from . import holdings
from .distributions import flatten
from .filings import accepted
from .history import session_dates
from .markets import parse_date, sheet
from .sources import SPY_ANNUALS, require

PERIODS = {2019: "0001752724-19-166260", 2020: "0001752724-20-236128"}
REPEATED_2019 = ["United Rentals, Inc.(a)", "United Technologies Corp.", "UnitedHealth Group, Inc."]


def number(s):
    return int(s.replace(",", ""))


def text_schedule(blob):
    body = blob.decode("latin1")
    head = re.search(r"COMMON STOCKS\s+SHARES\s+VALUE", body, re.IGNORECASE)
    end = re.search("Total (?:Common Stocks|Investments)", body, re.IGNORECASE)
    require(head is not None and end is not None and head.end() < end.start(), "missing schedule")
    for line in body[head.end() : end.start()].splitlines():
        # A repeated page heading such as SEPTEMBER 30, 2005 also ends in two numbers.
        if re.fullmatch(r"SEPTEMBER 30, \d{4}", line.strip(), re.IGNORECASE):
            continue
        row = re.search(r"\s(\d[\d,]*)\s+\$?\s*(\d[\d,]*)\s*$", line)
        if row:
            # Printed text may span lines. Never use these partial descriptions as identifiers.
            yield number(row[1]), number(row[2]), None


def html_schedule(blob):
    for tr in html.fromstring(blob).xpath("//tr"):
        cells = [" ".join(td.text_content().split()) for td in tr.xpath("./td")]
        fields = [s for s in cells if s and s != "$"]
        if fields and fields[0].lower().startswith("total common stocks"):
            return
        if len(fields) == 3 and all(re.fullmatch(r"\d[\d,]*", s) for s in fields[1:]):
            yield number(fields[1]), number(fields[2]), fields[0]
    raise ValueError("review end of printed holdings")


def reconcile(rows, total, year):
    """Allow just one specifically identified erratum. Never blindly drop duplicated holdings."""
    require(rows and all(n > 0 and v > 0 for n, v, _ in rows), "nonpositive or absent positions")
    excess = sum(v for _, v, _ in rows) - total
    if not excess:
        return rows, {"raw": len(rows), "removed": 0, "excess_dollars": 0}
    require(year == 2019 and excess > 0, "unreconciled schedule")
    starts = [
        i
        for i in range(len(rows) - 5)
        if rows[i : i + 3] == rows[i + 3 : i + 6]
        and [r[2] for r in rows[i : i + 3]] == REPEATED_2019
    ]
    require(len(starts) == 1, "review 2019 repeated items")
    i = starts[0]
    revised = rows[:i] + rows[i + 3 :]
    require(
        sum(v for _, v, _ in revised) == total, "duplicate block does not fully explain difference"
    )
    return revised, {"raw": len(rows), "removed": 3, "excess_dollars": excess}


def fiscal_schedule(path, year):
    raw = path.read_bytes()
    text = flatten(raw)
    require(f"ANNUAL REPORT SEPTEMBER 30, {year}" in text[:1400].upper(), "mismatched year")
    total = re.search(
        r"Total (?:Common Stocks|Investments).{0,95}?\bCost\s*\$?\s*[\d,]+\)\.*\s*\$?\s*([\d,]+)",
        text,
        re.IGNORECASE,
    )
    require(total is not None, "missing aggregate schedule value")
    parse = html_schedule if year >= 2010 else text_schedule
    positions, info = reconcile(list(parse(raw)), number(total[1]), year)
    return positions, info, text


def lot_limits(rows):
    """Rows unaffordable and minimum capital for a given cross-sectional fraction.

    Use whole-dollar display bounds before the per-share division. This is a
    test of nominal granularity, not a feasible or simultaneous allocation.
    """
    budget = holdings.BALANCES
    slots = holdings.SLOTS
    values = sorted(Decimal(v) * slots / n for n, v, _ in rows)
    limits = {str(b): sum(x > b for x in values) for b in budget}
    uncertain = {
        str(b): sum(abs(2 * (v * slots - n * b)) <= slots for n, v, _ in rows) for b in budget
    }
    return {
        "rows": len(rows),
        "over_one_equal_slot": limits,
        "rounding_sensitive_rows": uncertain,
        "capital_for_95pct_rows_usd": int(
            values[ceil(len(values) * 0.95) - 1].to_integral_value(rounding=ROUND_CEILING)
        ),
    }


def units_and_assets(text):
    # The 2007 and 2008 tables literally spell the fund units "SDPR".
    match = re.search(
        r"\$\s*([\d,]+)\s*=*\s*NET ASSET VALUE PER (?:SPDR|SDPR|UNIT)\.*\s*\$\s*([\d.]+)\s*.{0,180}?UNLIMITED UNITS AUTHORIZED.{0,108}?\s+(\d{1,3},\d{3},\d{3}(?:,\d{3})?)",
        text,
        re.IGNORECASE,
    )
    require(match is not None, "review year-end balance sheet")
    assets, units = number(match[1]), number(match[3])
    require(
        abs(Decimal(assets) / units - Decimal(match[2])) <= Decimal("0.005"),
        "net asset value outside rounding interval",
    )
    return units, assets


def at_boundaries(path, years, sessions):
    ends = {}
    for year in years:
        idx = bisect_right(sessions, date(year, 9, 30))
        require(0 < idx < len(sessions), "missing neighboring sessions")
        ends[year] = (sessions[idx - 1], sessions[idx])
    selected = {d for a in ends.values() for d in a}
    values = {}
    with sheet(path) as tab:
        for i, r in enumerate(tab.iter_rows(values_only=True)):
            if i == 3:
                require(
                    r[:4] == ("Date", "NAV", "Shares Outstanding", "Total Net Assets"),
                    "unexpected sponsor columns",
                )
            if i < 4 or not isinstance(r[1], (int, float)):
                continue
            d = parse_date(r[0], "%d-%b-%Y")
            if d not in selected:
                continue
            require(d not in values, "duplicate year-end share count")
            if r[2:4] == ("-", "-"):
                values[d] = None
            else:
                require(r[2] > 0 and int(r[2]) == r[2] and r[3] > 0, "sponsor unit count or assets")
                values[d] = (int(r[2]), Decimal(str(r[3])), Decimal(str(r[1])))
    require(values.keys() == selected, "missing boundary observation")
    return {y: (values[a], values[b]) for y, (a, b) in ends.items()}


def label(n):
    n = re.sub(r"(\([a-g]\))+$", "", n)
    return re.sub("[^a-z0-9]", "", unicodedata.normalize("NFKC", n).casefold())


def unique(rows):
    labels = Counter(label(n) for _, _, n in rows)
    return {label(n): (q, v) for q, v, n in rows if label(n) and labels[label(n)] == 1}


def compare_quotes(annual, port):
    """Name pairs are one check. Comparing sorted valuations is a different diagnostic."""
    require(len(annual) == len(port) > 0, "check coverage")
    a, b = unique(annual), unique(port)
    common = a.keys() & b.keys()
    require(common, "no unambiguous common names")
    qty_diff = [a[k][0] - b[k][0] for k in common]
    residuals = [abs(a[k][1] - a[k][0] * b[k][1] / b[k][0]) for k in common]

    def per_share(row):
        return Decimal(row[1]) / row[0]

    aligned = list(zip(sorted(annual, key=per_share), sorted(port, key=per_share), strict=True))
    gaps = [abs(per_share(x) - per_share(y)) for x, y in aligned]
    errors = [abs(a[1] - a[0] * per_share(b)) for a, b in aligned]
    return {
        "named_pairs": len(common),
        "annual_quantity_above": sum(x > 0 for x in qty_diff),
        "annual_quantity_below": sum(x < 0 for x in qty_diff),
        "named_residual_over_half_dollar": sum(x > Decimal("0.5") for x in residuals),
        "named_max_abs_residual_dollars": str(round(max(residuals), 4)),
        "sorted_valuation_over_half_dollar": sum(x > Decimal("0.5") for x in errors),
        "sorted_max_dollar_residual": str(round(max(errors), 4)),
        "sorted_max_abs_unit_price_gap_usd": str(round(max(gaps), 10)),
    }


def nport(paths, year, annual, sponsor):
    period = f"{year}-09-30"
    key = f"nport_spy_{period}"
    timing = accepted(paths[key + "_index"], PERIODS[year])
    require(timing.date() > date.fromisoformat(period), "incorrect filing chronology")
    filed = re.findall(
        r"Filing Date (\d{4}-\d\d-\d\d)", flatten(paths[key + "_index"].read_bytes())
    )
    require(
        len(filed) == 1 and date.fromisoformat(filed[0]) >= timing.date(), "review SEC filing date"
    )
    doc = ElementTree.fromstring(paths[key].read_bytes())
    nav = Decimal(doc.findtext(".//{*}fundInfo/{*}netAssets"))
    rows = holdings.extract(paths[key], 884394, "N/A", period)
    positions = []
    for r in rows:
        require(holdings.price(r) is not None, "unexpected N-PORT denomination")
        quantity = Decimal(r.findtext("{*}balance"))
        require(quantity == int(quantity), "non-integer shares")
        positions.append((int(quantity), Decimal(r.findtext("{*}valUSD")), r.findtext("{*}name")))
    diff = sum(v for _, v, _ in annual) - sum(v for _, v, _ in positions)
    return {
        "accepted_et": timing.isoformat(),
        "filing_date": filed[0],
        "positions": len(positions),
        "net_assets_equal_same_day_sponsor": nav == sponsor[1],
        "annual_minus_nport_stock_value_usd": str(round(diff, 2)),
        "same_slot_counts": lot_limits(annual)["over_one_equal_slot"]
        == lot_limits(positions)["over_one_equal_slot"],
        **compare_quotes(annual, positions),
    }


def audit(paths):
    sessions = session_dates(paths["cal_XNYS"])
    day_units = at_boundaries(paths["spy_nav"], range(2004, 2021), sessions)
    positions, issues, counts, nports = {}, {}, {}, {}
    for k in SPY_ANNUALS:
        y = int(k[:4])
        rows, details, text = fiscal_schedule(paths[f"spy_annual_{k}"], y)
        if k.endswith("A"):
            require(
                Counter((n, v) for n, v, _ in positions[y]) == Counter((n, v) for n, v, _ in rows),
                "amendment changed positions",
            )
            continue
        positions[y] = rows
        if details["removed"]:
            issues[k] = details
        if y not in day_units:
            continue
        current, following = day_units[y]
        if current is None or following is None:
            continue
        units, assets = units_and_assets(text)
        counts[k] = {
            "annual_minus_sponsor_shares_at_year_end": units - current[0],
            "annual_minus_sponsor_shares_next_session": units - following[0],
            "annual_minus_sponsor_net_assets_usd": str(round(assets - current[1], 2)),
            "per_unit_nav_gap_usd": str(round(Decimal(assets) / units - current[2], 8)),
        }
        if y in PERIODS:
            nports[k] = nport(paths, y, rows, current)
    require(
        set(positions) == set(range(2000, 2021)) and set(nports) == set(map(str, PERIODS)),
        "incomplete comparison",
    )
    return {
        "slots": holdings.SLOTS,
        "annual_snapshots": {str(y): lot_limits(rows) for y, rows in positions.items()},
        "investments_total_reconciliations": issues,
        "sponsor_boundary_missing": sorted(y for y, v in day_units.items() if None in v),
        "annual_vs_daily_units": counts,
        "annual_vs_nport": nports,
    }
