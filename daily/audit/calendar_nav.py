"""Check SPY calendar-year prospectus calculations separately from fiscal or account records."""

import json
import re
from bisect import bisect_left, bisect_right
from datetime import date, datetime, timedelta
from decimal import Decimal as D

from lxml import html

from . import cadence, history, markets, nav_check
from .benchmark_reports import once, rates
from .distributions import flatten
from .sources import ROOT, SPY_PROSPECTUSES, digest, require

PLAN = ROOT / "spec" / "calendar_nav.json"
T2 = date(2017, 9, 5)
SPECIAL = date(2004, 11, 15)
LAST = date(2012, 1, 31)


def scheduled(year, month, days):
    """An XNYS session proxy under the regular schedule. Not a settlement calendar."""
    require(month in (3, 6, 9, 12), "non-quarterly month")
    lo = date(year, month, 15)
    friday = lo + timedelta(days=(4 - lo.weekday()) % 7)
    n = bisect_right(days, friday) - 1
    after = date(year + (month + 1) // 12, (month + 1) % 12 + 1, 1)
    i = bisect_left(days, after)
    require(
        0 <= n
        and i < len(days)
        and n + 2 < i
        and (friday - days[n]).days <= 4
        and 1 <= (after - days[i - 1]).days <= 5,
        "incomplete calendar",
    )
    ex = days[n]
    return ex, days[n + (2 if ex < T2 else 1)], days[i - 1]


def payments(paths, days):
    schedule = {
        (year, month): scheduled(year, month, days)
        for year in range(1998, 2022)
        for month in (3, 6, 9, 12)
        if date(year, month, 1) <= history.END
    }
    observed = {}
    exceptions = []
    with markets.sheet(paths["spy_distributions"]) as tab:
        for r in tab.iter_rows(min_row=2, values_only=True):
            if r[1] != "SPY":
                continue
            row = tuple(markets.parse_date(r[i], "%m/%d/%Y") for i in (3, 4, 5))
            ex = row[0]
            if not history.START <= ex <= history.END or ex == SPECIAL:
                continue
            key = ex.year, ex.month
            require(key in schedule and key not in observed, "review distribution type")
            observed[key] = row
            if row != schedule[key]:
                exceptions.append(
                    {"file": list(map(str, row)), "calendar": list(map(str, schedule[key]))}
                )
    require(observed.keys() == schedule.keys(), "missing regular ex date")
    out = {
        "quarters": len(observed),
        "matches_ex_record_pay": [
            sum(row[i] == schedule[k][i] for k, row in observed.items()) for i in range(3)
        ],
        "ex_before_friday": sorted(str(r[0]) for r in schedule.values() if r[0].weekday() != 4),
        "exceptions": exceptions,
    }
    return out, observed


def read_note(s, filed_year):
    require(
        "SPY" in s
        and re.search(
            r"third (?:\(3rd\) )?Friday in each of March, June, September and December", s
        )
        and "immediately preceding Business Day" in s
        and "on the last Business Day of April, July, October and January" in s,
        "review regular terms",
    )
    rule = once(
        r"on the (first|second)(?: \(\d\w\w\))? Business Day following the Ex-Dividend Date", s
    )
    require(rule == ("second" if filed_year < 2018 else "first"), "review record-day rule")
    i = s.index("actual reinvestment price")
    note = s[i - 300 : i + 165]
    day = [
        datetime.strptime(d, "%m/%d/%y").date() for d in re.findall(r"\b\d\d?/\d\d?/\d\d\b", note)
    ]
    require(
        len(day) == 3
        and [(d.year, d.month) for d in day]
        == [(filed_year - 1, 12), (filed_year - 1, 12), (filed_year, 1)]
        and "reinvested price" in note
        and "NAV" in note,
        "check December note",
    )
    return day, rule


def pretax(s, year):
    require(2004 <= year <= 2011, "calendar-year scope")
    row = once(
        rf"Average Annual Total Returns \(for periods ending December 31, {year}\) "
        r"Past (?:Past Past )?One Year (?:Past )?Five Years (?:Past )?Ten Years .{1,75}?Return Before Taxes (?:\(\d\))+ (.{1,55}?) Return After Taxes",
        s,
    )
    return rates(row, 4 if year < 2006 else 3)[:2]


def disclosures(paths, days, actual):
    info, quotes = {}, {}
    require("2009" in SPY_PROSPECTUSES and "2009b" in SPY_PROSPECTUSES, "missing second filing")
    for k, (accession, filename) in SPY_PROSPECTUSES.items():
        y = int(k[:4])
        index = flatten(paths[f"spy_prospectus_index_{k}"].read_bytes())
        raw = paths[f"spy_prospectus_{k}"].read_bytes()
        require(
            filename.encode() in raw[:1000]
            and "CIK : 0000884394" in index
            and "Form 485BPOS" in index
            and accession in index
            and filename in index,
            "wrong prospectus",
        )
        accepted = datetime.fromisoformat(once(r"Accepted (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)", index))
        require(
            accepted.year == y and accepted.month == (2 if k.endswith("b") else 1),
            "check filing date",
        )
        s = " ".join(" ".join(html.fromstring(raw).itertext()).split())
        (ex, label, pay), rule = read_note(s, y)
        row = actual[(y - 1, 12)]
        require((row[0], row[2]) == (ex, pay), "December event differs")
        last = days[bisect_left(days, date(y, 1, 1)) - 1]
        info[k] = {
            "accepted_et": str(accepted),
            "record_lag_in_text": rule,
            "december_ex": str(ex),
            "printed_year_end_nav_date": str(label),
            "last_session": str(last),
            "january_reinvestment_date": str(pay),
            "filed_before_reinvestment_day": accepted.date() < pay,
        }
        if y <= 2012:
            q = pretax(s, y - 1)
            require(quotes.setdefault(y - 1, q) == q, "new prospectus numbers")
    return info, quotes


def gaps(pair, prices, terms, quoted, years):
    """Convert to the same units as the displayed pretax average annual total return."""
    vals = []
    for side in (-1, 0, 1):
        gross = 1 + nav_check.net_bp(*pair, prices, *terms, side) / 10000
        vals.append((gross ** (D(1) / years) - 1) * 10000 - quoted)
    lo, mid, hi = vals
    require(lo <= mid <= hi, "check precision bounds")
    return {
        "error_bp": float(round(mid, 4)),
        "within_half_bp": abs(mid) <= D("0.5"),
        "wide_error_bounds_bp": [float(round(x, 4)) for x in (lo, hi)],
        "within_wide_bounds": lo <= D("0.5") and hi >= D("-0.5"),
    }


def check(year, years, nav, dist, quoted):
    first = year - years + 1
    require(2004 <= first <= year <= 2011 and years in (1, 5), "registered span")
    a, b = (max(d for d in nav if d.year == y) for y in (first - 1, year))
    pair = nav[a], nav[b]
    immediate = nav_check.terms(a, b, dist, nav_check.ASSUMED, "due_on_ex_reinvest_paid")
    last_ex = max(d for d in dist if d <= b)
    pay, amount = dist[last_ex]
    require(
        last_ex.month == 12
        and last_ex.year == year
        and b < pay
        and amount == immediate[1]
        and len(immediate[0]) + 1 == years * 4 + int(a < SPECIAL <= b),
        "check pending right",
    )
    after = ([*immediate[0], (pay, amount)], D(0))
    return {
        "contains_estimated_2006_date": a < nav_check.FLAG <= b,
        "december_endpoint": gaps(pair, nav, immediate, quoted, years),
        "subsequent_january_diagnostic": gaps(pair, nav, after, quoted, years),
    }


def audit(paths):
    require(json.loads(PLAN.read_bytes())["id"] == "R1-SPY-calendar-prices", "wrong plan")
    days, _ = cadence.read_calendar(paths["cal_XNYS"])
    control, rows = payments(paths, days)
    info, quotes = disclosures(paths, days, rows)
    require(set(quotes) == set(range(2004, 2012)), "missing column")
    nav, dist = nav_check.series(paths, [d for d in days if date(2003, 12, 31) <= d <= LAST])
    return {
        "plan_sha256": digest(PLAN),
        "schedule_only": control,
        "dates": info,
        "repeat_2009_filing_same_one_five_year_numbers": True,
        "pretax_differences": {
            f"{y}-{n}y": check(y, n, nav, dist, quotes[y][int(n == 5)])
            for n in (1, 5)
            for y in range(2003 + n, 2012)
        },
    }
