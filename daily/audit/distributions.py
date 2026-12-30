"""Reconcile SPY distribution totals to fiscal years. No cash date or trading inference."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from itertools import pairwise

from lxml import html

from .markets import factor_rows
from .sources import SPY_ANNUALS, require

CENT = Decimal("0.01")
HALF_CENT = CENT / 2
UNIT = Decimal("0.0000001")
FISCAL = range(1999, 2021)


def flatten(blob: bytes) -> str:
    if b"<html" in blob[:1600].lower():
        s = " ".join(html.fromstring(blob).itertext())
    else:
        s = blob.decode("latin1")
    return " ".join(s.split())


def distribution_table(text, year):
    """Read the printed dates and amounts, including the early multi-line breakdowns."""
    require(
        f"ANNUAL REPORT SEPTEMBER 30, {year}" in text[:1400].upper()
        and "SPDR" in text[:1400].upper(),
        "review SPY identity or fiscal year on cover",
    )
    blocks = re.findall(
        r"Selected data for a (?:SPDR|Unit) outstanding(.{1,800}?)Net asset value, beginning of"
        r".{1,1500}?Less distributions from:(.{1,1100}?)Net asset value, end of",
        text,
        re.IGNORECASE,
    )
    require(len(blocks) == 1, "review distribution table structure")
    head, label = blocks[0]
    dates = re.findall(r"(?:9/30/|12/31/)\d\d\b", head)
    if dates:
        dates = [datetime.strptime(s, "%m/%d/%y").date() for s in dates]
    else:
        dates = [date(int(n), 9, 30) for n in re.findall(r"\b(?:19|20)\d{2}\b", head)]
        require(
            len(re.findall(r"September 30,", head, re.IGNORECASE)) == len(dates), "non-Sept date"
        )
    count = 6 if year <= 2001 else 5
    require(len(dates) == count, "check printed date columns")
    expected = [
        date(y, 9 if y >= 1997 else 12, 30 if y >= 1997 else 31)
        for y in range(year, year - count, -1)
    ]
    require(dates == expected, "fiscal years do not align with cover")
    if year <= 2001:
        parts = re.split("Total distributions", label, flags=re.IGNORECASE)
        require(len(parts) == 2, "need total including distributions in excess of income")
        label = parts[1]
    require("Net investment income" in label or year <= 2001, "missing income distributions")
    amounts = re.findall(r"\(\s*(\d+\.\d\d)\s*\)", label)
    require(len(amounts) == count, "ambiguous annual amount")
    return {d.year: Decimal(x) for d, x in zip(dates, amounts, strict=True) if d.year in FISCAL}


def index_info(text, accession, name, amended):
    filing = re.findall(r"Period of Report (\d{4}-\d\d-\d\d)", text)
    accepted = re.findall(r"Accepted (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", text)
    require(
        name in text
        and accession in text
        and ("Form N-30D/A" if amended else "Form N-30D ") in text
        and len(accepted) == len(filing) == 1,
        "review N-30D header or document identity",
    )
    return date.fromisoformat(filing[0]), datetime.fromisoformat(accepted[0])


def filings(paths):
    cents = defaultdict(set)
    observed = {}
    exceptions = {}
    crosschecks = Counter()
    for key, (acc, file) in SPY_ANNUALS.items():
        y = int(key[:4])
        blob = paths[f"spy_annual_{key}"].read_bytes()
        require(file.encode() in blob[:1600], "wrong EDGAR document")
        records = distribution_table(flatten(blob), y)
        for period, amount in records.items():
            cents[period].add(amount)
            crosschecks[period] += 1
        period, accepted = index_info(
            flatten(paths[f"spy_annual_index_{key}"].read_bytes()), acc, file, key.endswith("A")
        )
        expected = date(y, 9, 30)
        require(accepted.date() > expected, "filing predates printed period")
        if expected != period:
            exceptions[key] = {
                "index_period": str(period),
                "cover_and_table": str(expected),
                "accepted_et": str(accepted),
            }
        observed[key] = (accepted, records)
    for k, amendment in observed.items():
        if k.endswith("A"):
            first = observed[k[:-1]]
            require(first[0] < amendment[0] and first[1] == amendment[1], "reconcile amendments")
    require(
        set(cents) == set(FISCAL) and all(len(s) == 1 for s in cents.values()),
        "conflicting or missing fiscal totals",
    )
    return {k: next(iter(v)) for k, v in cents.items()}, {
        "reports_and_amendments": len(observed),
        "amendments_reconciled": sum(k.endswith("A") for k in observed),
        "fiscal_columns_checked_including_repeats": sum(crosschecks.values()),
        "index_period_disagreements": exceptions,
    }


def interval(ref, first, second, eps=UNIT):
    """Worst-case inversion if each printed factor can be off by a full last decimal."""
    require(ref > 0 and eps >= 0 and 0 < eps < first < second, "unsupported distribution")
    return (
        ref * (1 - (first + eps) / (second - eps)),
        ref * (1 - (first - eps) / (second + eps)),
    )


def overlaps(band, amount, radius):
    lo, hi = band
    require(lo <= hi and radius >= 0, "invalid uncertainty range")
    return lo <= amount + radius and amount - radius <= hi


def fiscal_year(d):
    return d.year + int(d.month > 9)


def audit(paths, days, cash, issuer):
    """Check current records ex post. Subsequent reports must never enter earlier signals."""
    reported, summary = filings(paths)
    rows = factor_rows(paths["factor_spy"])
    bounds = {}
    for (prior, f, s, price), (_, g, t, _) in pairwise(rows):
        if f == g:
            continue
        require(f.as_tuple().exponent == -7 and s == t == 1, "new precision or share basis")
        idx = bisect_right(days, prior)
        require(0 < idx < len(days) and days[idx - 1] == prior, "missing prior close")
        ex = days[idx]
        require(ex not in bounds, "two distributions need explicit aggregation")
        bounds[ex] = interval(price, f, g)
    require(cash.keys() == issuer.keys() == bounds.keys(), "missing distribution")
    annual = defaultdict(list)
    for d in cash:
        if fiscal_year(d) in FISCAL:
            annual[fiscal_year(d)].append(d)
    require(set(annual) == set(FISCAL), "incomplete fiscal coverage")
    miss = {"issuer": [], "implied": [], "implied_with_factor_tolerance": []}
    errors = {}
    for y, days_in_year in sorted(annual.items()):
        target = reported[y]
        gross = sum(issuer[d] for d in days_in_year)
        calculated = sum(cash[d] for d in days_in_year)
        band = tuple(sum(bounds[d][i] for d in days_in_year) for i in [0, 1])
        require(band[0] <= calculated <= band[1], "unexpected factor band")
        for key, value in (("issuer", gross), ("implied", calculated)):
            if not overlaps((value, value), target, HALF_CENT):
                miss[key].append(y)
        if not overlaps(band, target, HALF_CENT):
            miss["implied_with_factor_tolerance"].append(y)
        errors[y] = calculated - gross
    worst = max(errors, key=lambda y: abs(errors[y]))

    def consistent(mode):
        return sum(
            overlaps(
                bounds[d],
                (amount if mode is None else amount.quantize(CENT, rounding=mode)),
                Decimal("0.0000005"),
            )
            for d, amount in issuer.items()
        )

    return {
        **summary,
        "complete_fiscal_years": len(annual),
        "ex_dates_in_complete_fiscal_years": sum(map(len, annual.values())),
        "outside_half_cent_of_filing": miss,
        "largest_absolute_difference_fiscal_year": worst,
        "signed_difference_that_year_implied_minus_issuer": str(round(errors[worst], 8)),
        "precision_diagnostic_all_ex_dates": {
            "events": len(issuer),
            "factor_tolerance": str(UNIT),
            "distribution_tolerance_usd": "0.0000005",
            "compatible_with_issuer": consistent(None),
            "compatible_with_nearest_cent": consistent(ROUND_HALF_UP),
            "compatible_with_ceiling_cent": consistent(ROUND_CEILING),
            "above_issuer_by_half_cent_or_more": sum(
                cash[d] - v >= HALF_CENT for d, v in issuer.items()
            ),
            "below_issuer_by_half_cent_or_more": sum(
                v - cash[d] >= HALF_CENT for d, v in issuer.items()
            ),
        },
    }


def pending_at_checks(days, terms, start=date(1999, 1, 1), stop=date(2020, 12, 31)):
    """Count calendar exposures only. No assumed position, order, credit or return."""
    require(
        start <= stop and days and days[0] < start <= stop < days[-1], "need neighboring sessions"
    )
    require(days == sorted(set(days)), "calendar must be unique and increasing")
    require(terms and all(ex <= pay for ex, pay in terms.items()), "invalid payment sequence")
    rows = {"daily": [], "last_session_of_iso_week": [], "last_session_of_month": []}
    for d, following in pairwise(days):
        if not start <= d <= stop:
            continue
        pending = [pay for ex, pay in terms.items() if ex <= d < pay]
        flags = {
            "checks": True,
            "at_least_one_pending": bool(pending),
            "more_than_one_pending": len(pending) > 1,
            "check_on_payment_date": d in terms.values(),
            "next_session_still_before_payment": any(following < pay for pay in pending),
            "next_session_on_payment": following in pending,
        }
        rows["daily"].append(flags)
        if d.isocalendar()[:2] != following.isocalendar()[:2]:
            rows["last_session_of_iso_week"].append(flags)
        if (d.year, d.month) != (following.year, following.month):
            rows["last_session_of_month"].append(flags)
    require(rows["daily"], "empty check period")
    keys = rows["daily"][0].keys()
    return {
        "from": str(start),
        "through": str(stop),
        "dated_distributions_considered_including_neighbors": len(terms),
        **{
            name: {k: sum(r[k] for r in population) for k in keys}
            for name, population in rows.items()
        },
    }
