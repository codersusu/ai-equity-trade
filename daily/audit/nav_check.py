"""Reconcile SPY fund accounting bases for complete development years, not customer trades."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal as D
from itertools import pairwise
from math import prod

from . import distributions as dist
from . import history, markets
from .sources import ROOT, digest, require

PLAN = ROOT / "spec" / "nav_check.json"
YEARS = range(2005, 2012)
FLAG = date(2006, 6, 16)
RECORD = date(2006, 6, 20)
ASSUMED = date(2006, 7, 31)
CENT_HALF = D("0.005")
AMOUNT_HALF = D("0.0000005")
PRINT_HALF_BP = D("0.5")
METHODS = ("due_on_ex_reinvest_paid", "ex_reinvestment", "cash_dates_only")


def read_table(s, year):
    dist.distribution_table(s, year)  # checks the cover, dates and column order

    def five(pattern):
        vals = re.findall(pattern, s, re.IGNORECASE)
        require(len(vals) == 1, "financial highlights did not match")
        return vals[0]

    def endpoint(which):
        text = five(r"Net asset value, " + which + r" of year[. ]+((?:\$\s*\d+\.\d\d\s*){5})")
        return [D(x) for x in re.findall(r"\d+\.\d\d", text)]

    ret = five(r"Total investment return(?:\(\d+\))?[. ]+(.{1,105}?)Ratios and supplemental")
    parts = re.findall(r"(\(?\d+\.\d\d\s*\)?)\s*%", ret)
    require(len(parts) == 5, "return columns not aligned")

    def signed(v):
        v = v.strip()
        require(v.startswith("(") == v.endswith(")"), "bad loss notation")
        x = D(v.strip("() "))
        return (-x if v.startswith("(") else x) * 100

    quoted = [signed(v) for v in parts]
    note = bool(
        re.search(
            r"reinvested at the net asset value per (?:share|Unit) on the respective payment dates",
            s,
            re.IGNORECASE,
        )
    )
    require(note == (year >= 2007), "audit reinvestment note")
    section = five(
        r"(FREQUENCY DISTRIBUTION OF DISCOUNTS AND PREMIUMS.{100,1400}?)COMPARISON OF TOTAL RETURNS"
    )
    require(
        "bid/ask" in section.lower() and f"september 30, {year}" in section.lower(),
        "premium table date or definition changed",
    )
    discounts = re.findall(
        r"\b(\d{4})[. ]+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\b", section
    )
    require(
        [int(r[0]) for r in discounts] == list(range(year, year - 5, -1)),
        "unexpected premium columns",
    )
    results = {}
    for start, end, bp, row in zip(
        endpoint("beginning"), endpoint("end"), quoted, discounts, strict=True
    ):
        counts = [int(x) for x in row[1:]]
        results[int(row[0])] = {
            "start": str(start),
            "end": str(end),
            "reported_bp": int(bp),
            "above_50": sum(counts[:3]),
            "below_50": sum(counts[3:]),
        }
    return results, note


def annual(paths):
    repeated = {}
    notes = []
    n_labels = 0
    for report in (*YEARS, "2011A"):
        year = int(str(report)[:4])
        s = dist.flatten(paths[f"spy_annual_{report}"].read_bytes())
        values, note = read_table(s, year)
        if note:
            notes.append(str(report))
        for y, rec in values.items():
            if y not in YEARS:
                continue
            n_labels += 1
            if y in repeated:
                require(
                    repeated[y] == rec,
                    "different version of financial highlights or premium counts",
                )
            else:
                repeated[y] = rec
    require(set(repeated) == set(YEARS), "missing annual data")
    for a, b in pairwise(YEARS):
        require(repeated[a]["end"] == repeated[b]["start"], "inconsistent NAV boundary")
    return repeated, notes, n_labels


def series(paths, days):
    lo, hi = days[0], days[-1]
    nav = {}
    with markets.sheet(paths["spy_nav"]) as tab:
        for i, row in enumerate(tab.iter_rows(values_only=True)):
            if i == 3:
                require(row[:2] == ("Date", "NAV"), "bad NAV fields")
            if i < 4 or not isinstance(row[1], (int, float)):
                continue
            t = markets.parse_date(row[0], "%d-%b-%Y")
            if lo <= t <= hi:
                require(row[1] > 0 and t not in nav, "NAV date or price")
                nav[t] = D(str(row[1]))
    require(set(nav) == set(days), "unexplained NAV date")
    income = {}
    with markets.sheet(paths["spy_distributions"]) as tab:
        for row in tab.iter_rows(min_row=2, values_only=True):
            if row[1] != "SPY":
                continue
            ex, rec, pay = [markets.parse_date(row[i], "%m/%d/%Y") for i in (3, 4, 5)]
            if not (lo < ex <= hi or lo < pay <= hi):
                continue
            if ex == FLAG:
                require(rec == RECORD and pay == FLAG, "2006 anomaly has been revised")
            else:
                require(ex <= rec <= pay, "invalid cash event")
            value = sum(D(str(v or 0).strip()) for v in row[6:9])
            require(value > 0 and ex not in income, "distribution value or duplicate")
            income[ex] = (pay, value)
    require(FLAG in income and date(2004, 11, 15) in income, "incomplete distribution history")
    return nav, dict(sorted(income.items()))


def terms(start, end, income, day, method):
    """Build multipliers for disjoint cash rights. Return any terminal receivable separately."""
    require(start < end and method in METHODS, "invalid accounting specification")
    events = []
    outstanding = D(0)
    previous_pay = None
    for ex, (pay, amount) in sorted(income.items()):
        if ex == FLAG:
            pay = day
        require(pay >= ex and amount > 0, "invalid distribution")
        if method == "cash_dates_only":
            if start < pay <= end:
                events.append((pay, amount))
            continue
        if not start < ex <= end:
            continue
        if method == "ex_reinvestment":
            events.append((ex, amount))
            continue
        require(previous_pay is None or previous_pay < ex, "overlapping rights require a ledger")
        previous_pay = pay
        if pay <= end:
            events.append((pay, amount))
        else:
            outstanding += amount
    return events, outstanding


def net_bp(start, end, nav, events, receivable, side=0):
    """side +/- 1 expands all input ranges in the same favorable/unfavorable direction."""
    require(side in {-1, 0, 1} and start > CENT_HALF and end > CENT_HALF, "price bounds")
    v = side * CENT_HALF
    q = side * AMOUNT_HALF
    for t, amt in events:
        require(t in nav and nav[t] > CENT_HALF and amt > AMOUNT_HALF, "missing reinvestment quote")
    ratio = prod(1 + (amt + q) / (nav[t] - v) for t, amt in events)
    terminal = receivable + q if receivable else D(0)
    return 10000 * ((end + v + terminal) * ratio / (start - v) - 1)


def diff(start, end, nav, calendar, reported):
    errors = [net_bp(start, end, nav, *calendar, side) - reported for side in (-1, 0, 1)]
    lo, point, hi = errors
    require(lo <= point <= hi, "precision interval inverted")
    return {
        "difference_bp": float(round(point, 2)),
        "within_annual_display": abs(point) <= PRINT_HALF_BP,
        "enlarged_difference_range_bp": [float(round(x, 2)) for x in (lo, hi)],
        "within_enlarged_bounds": lo <= PRINT_HALF_BP and hi >= -PRINT_HALF_BP,
    }


def premium(days, closes, nav):
    require(days and list(days) == sorted(set(days)), "calendar duplicates")
    require(
        all(t in nav and t in closes and min(nav[t], closes[t]) > 0 for t in days), "missing price"
    )

    def counts(values):
        return {"above_50": sum(x >= 50 for x in values), "below_50": sum(x <= -50 for x in values)}

    values = [(closes[t] - nav[t]) * 10000 / nav[t] for t in days]
    bases = [D(x).quantize(D(1)) for x in values]
    return {
        "days": len(days),
        **counts(values),
        "within_half_bp_of_threshold": sum(abs(abs(v) - 50) <= PRINT_HALF_BP for v in values),
        "whole_bp": counts(bases),
    }


def candidate_check(start, end, days, nav, income, pair, reported):
    """Later dates crossing another ex date need explicit non-compounding of the pending right."""
    dates = [d for d in days if RECORD < d <= end]
    require(
        dates and ASSUMED in dates and end == dates[-1], "unexpected hypothetical payment window"
    )
    point = []
    wide = []
    overlap = []
    early = {x: (p, a) for x, (p, a) in income.items() if start < x < FLAG}
    later = [(x, p, a) for x, (p, a) in income.items() if FLAG < x <= end]
    require(
        len(later) == 1 and later[0][1] > end and all(p < FLAG for p, _ in early.values()),
        "unexpected 2006 rights",
    )
    next_ex, _, next_dividend = later[0]
    for d in dates:
        if d < next_ex:
            cal = terms(start, end, income, d, METHODS[0])
            gaps = diff(*pair, nav, cal, reported)
            small = gaps["within_annual_display"]
            big = gaps["within_enlarged_bounds"]
        else:
            overlap.append(d)
            # If September goes ex before the June proceeds can be reinvested,
            # September's entitlement does not grow with that payment. The
            # payment on the ex date itself cannot earn it either.
            errors = []
            for side in (-1, 0, 1):
                v = side * CENT_HALF
                q = side * AMOUNT_HALF
                multiple = prod(1 + (a + q) / (nav[p] - v) for p, a in early.values())
                value = (
                    (pair[1] + v) * (1 + (income[FLAG][1] + q) / (nav[d] - v)) + next_dividend + q
                )
                errors.append(10000 * (value * multiple / (pair[0] - v) - 1) - reported)
            small = abs(errors[1]) <= PRINT_HALF_BP
            big = errors[0] <= PRINT_HALF_BP and errors[2] >= -PRINT_HALF_BP
        if small:
            point.append(d)
        if big:
            wide.append(d)
    require(set(point) <= set(wide), "lost date expanding uncertainty")
    return {
        "considered": len(dates),
        "overlap_requires_separate_accounting": len(overlap),
        "within_annual_display": len(point),
        "within_enlarged_bounds": len(wide),
        "july_31_display": ASSUMED in point,
        "july_31_enlarged": ASSUMED in wide,
    }


def audit(paths):
    history.check_prospectus(paths["spy_prospectus_2006"])
    official, notes, n_labels = annual(paths)
    daily = history.session_dates(paths["cal_XNYS"])
    ends = {y: max(t for t in daily if t <= date(y, 9, 30)) for y in range(2004, 2012)}
    days = [t for t in daily if ends[2004] <= t <= ends[2011]]
    nav, income = series(paths, days)
    closes = markets.bar_window(paths["bars_spy"], days[0], days[-1])
    require(set(closes) == set(days), "close coverage")
    result = {}
    for y, r in official.items():
        start, end = ends[y - 1], ends[y]
        obs = {
            "start_session": start.isoformat(),
            "end_session": end.isoformat(),
            "annual_table": r,
            "sponsor_navs": [str(nav[start]), str(nav[end])],
            "lean_close_vs_nav": premium([d for d in days if start < d <= end], closes, nav),
        }
        for basis, pair in (
            ("sponsor", (nav[start], nav[end])),
            ("highlights", (D(r["start"]), D(r["end"]))),
        ):
            obs[basis] = {}
            for method in METHODS:
                cal = terms(start, end, income, ASSUMED, method)
                obs[basis][method] = diff(*pair, nav, cal, r["reported_bp"])
            if y == 2006:
                broken = terms(start, end, income, FLAG, METHODS[0])
                obs[basis]["wrong_order_diagnostic"] = diff(*pair, nav, broken, r["reported_bp"])
                obs[basis]["alternative_dates"] = candidate_check(
                    start, end, days, nav, income, pair, r["reported_bp"]
                )
        result[str(y)] = obs
    return {
        "plan_sha256": digest(PLAN),
        "reports_with_pay_reinvestment_note": notes,
        "reported_columns": n_labels,
        "flagged_date_assumed_only": ASSUMED.isoformat(),
        "fiscal": result,
    }
