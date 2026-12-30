"""Coverage, event identity and units in the entire pinned LEAN daily example up to March 2021.

No returns, trading signals, optimization or portfolio evaluation.
"""

import csv
import re
from bisect import bisect_right
from datetime import date, datetime
from decimal import Decimal
from itertools import pairwise
from statistics import median

from lxml import html

from . import distributions
from .markets import bar_window, factor_rows, parse_date, sheet, table
from .sources import require

START = date(1998, 1, 2)
END = date(2021, 3, 31)
QQQ_START = date(1999, 3, 10)


def session_dates(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.reader(f)
        require(next(rows)[:3] == ["", "open", "close"], "calendar format")
        days = [d for r in rows if START <= (d := date.fromisoformat(r[0][:10])) <= END]
    require(
        days == sorted(set(days)) and days[0] == START and days[-1] == END, "calendar span or order"
    )
    return days


def map_gaps(expected, observed, entries):
    """LEAN map dates are inclusive through-dates."""
    require(expected and observed and not set(observed) - set(expected), "unexpected quote date")
    require([d for d, _ in entries] == sorted({d for d, _ in entries}), "unordered code map")
    require(
        entries[0][0] == min(expected) and entries[-1][0] >= max(expected),
        "map does not span prices",
    )
    by_symbol = {}
    for d in expected:
        code = next(x for last, x in entries if d <= last)
        row = by_symbol.setdefault(code, {"expected": 0, "missing": 0})
        row["expected"] += 1
        row["missing"] += int(d not in observed)
    missing = set(expected) - set(observed)
    return {
        "expected": len(expected),
        "observed": len(observed),
        "missing": len(missing),
        "first_missing": str(min(missing)) if missing else None,
        "last_missing": str(max(missing)) if missing else None,
        "by_mapped_symbol": by_symbol,
    }


def extract_events(calendar, prices, rows):
    """Infer terms from the factor transitions, maintaining the historical denomination."""
    implied = {}
    splits = {}
    unavailable = 0
    for (prior, f1, s1, ref), (_, f2, s2, _) in pairwise(rows):
        if not (START <= prior < END) or (f1, s1) == (f2, s2):
            continue  # initial unit anchor has a dummy reference price
        k = bisect_right(calendar, prior)
        require(0 < k < len(calendar) and calendar[k - 1] == prior, "reference is not a session")
        ex = calendar[k]
        require(ref > 0 and min(f1, f2, s1, s2) > 0, "invalid factor")
        if prior not in prices:
            unavailable += 1
        else:
            require(prices[prior] == ref, "reference price disagrees")
        require(f1 == f2 or s1 == s2, "compound event needs independent price check")
        if f1 != f2:
            require(f1 < f2 and ex not in implied, "negative or duplicate distribution")
            implied[ex] = ref * (1 - f1 / f2)
        else:
            require(ex not in splits, "duplicate split")
            splits[ex] = s2 / s1
    return implied, splits, unavailable


def differences(implied, issuer):
    require(implied and implied.keys() == issuer.keys(), "dividend date mismatch")
    diffs = {d: abs(x - issuer[d]) for d, x in implied.items()}
    worst = max(diffs, key=diffs.get)
    return {
        "matched_events": len(diffs),
        "max_absolute_error_usd": str(round(diffs[worst], 8)),
        "worst_date": str(worst),
        "median_absolute_error_usd": str(round(median(diffs.values()), 8)),
        "at_least_threshold_usd": {
            k: sum(v >= Decimal(k) for v in diffs.values()) for k in ("0.0001", "0.001", "0.005")
        },
    }


def payment_check(ex, record, pay):
    """Mark implausible sequences pending source confirmation. Never supply a replacement date."""
    if pay < record or record < ex:
        return {
            "ex": str(ex),
            "record": str(record),
            "pay_as_reported": str(pay),
            "status": "quarantined",
            "cash_available_at": None,
        }
    return None


def check_prospectus(path):
    doc = html.fromstring(path.read_bytes())
    content = " ".join(doc.text_content().split())
    require(
        "SPDR TRUST SERIES 1" in content
        and "The payment of dividends is made on the last Business Day in the calendar month following each Ex-Dividend Date"
        in content,
        "SPY payment policy needs review",
    )
    require(
        "The ex-date for the Special Dividend was November 15, 2004, and the payment date was December 2, 2004"
        in content,
        "special distribution needs review",
    )


def spy_history(paths, days, cash):
    check_prospectus(paths["spy_prospectus_2006"])
    issuer = {}
    lags = []
    dated = {}
    quarantined = []
    special = False
    with sheet(paths["spy_distributions"]) as tab:
        for r in tab.iter_rows(min_row=2, values_only=True):
            if r[1] != "SPY":
                continue
            d = parse_date(r[3], "%m/%d/%Y")
            if not START <= d <= END:
                continue
            require(d not in issuer, "duplicate SPY ex date, check classes")
            issuer[d] = sum(Decimal(str(x or 0).strip()) for x in r[6:9])
            register, pay = [parse_date(r[k], "%m/%d/%Y") for k in (4, 5)]
            require(issuer[d] > 0, "review fund distributions")
            if flag := payment_check(d, register, pay):
                quarantined.append(flag)
                continue
            if d == date(2004, 11, 15):
                special = register == date(2004, 11, 17) and pay == date(2004, 12, 2)
            lags.append((pay - d).days)
            dated[d] = pay
    require(special and lags, "check 2004 extraordinary distribution")
    nav = set()
    with sheet(paths["spy_nav"]) as tab:
        for r in tab.iter_rows(min_row=5, values_only=True):
            if not r[0] or not isinstance(r[1], (int, float)):
                continue
            d = parse_date(r[0], "%d-%b-%Y")
            if START <= d <= END:
                require(d not in nav and r[1] > 0, "check SPY NAV series")
                nav.add(d)
    require(nav, "SPY NAV missing")
    return {
        "distributions": differences(cash, issuer),
        "distribution_fiscal_review": distributions.audit(paths, days, cash, issuer),
        "pending_at_review": distributions.pending_at_checks(days, dated),
        "special_payment_2004_confirmed_against_filing": special,
        "payment_dates_to_investigate": quarantined,
        "chronological_payment_rows": len(lags),
        "chronological_ex_to_pay_days_min_median_max": [min(lags), median(lags), max(lags)],
        "nav_first_observed_in_window": str(min(nav)),
        "nav_days": len(nav),
        "nav_dates_outside_calendar": sorted(map(str, nav - set(days))),
        "sessions_after_first_without_nav": sum(d >= min(nav) and d not in nav for d in days),
    }


def apple_date(label):
    """Issuer mixes full and abbreviated English months and footnote markers."""
    return datetime.strptime(label[:3] + label[label.index(" ") :].rstrip("*"), "%b %d, %Y").date()


def match_apple(days, cash, splits, rows):
    """Record dates are not ex-dates. Match within a week and report discrepancies."""
    session_id = {d: i for i, d in enumerate(days)}
    amounts = {}
    exceptions = []
    actions = {}
    for r in rows:
        if len(r) != 5 or not re.search(r"\d{4}\*?$", r[2]):
            continue
        payable = apple_date(r[2])
        if not START <= payable <= END:
            continue
        if r[4].endswith("Stock Split"):
            require(payable not in actions, "duplicate issuer split")
            actions[payable] = Decimal(r[4].split("-")[0])
            continue
        require(r[4] == "Regular Cash", "check new distribution category")
        record = apple_date(r[1])
        dates = [d for d in cash if 0 <= (record - d).days < 8]
        require(
            len(dates) == 1 and dates[0] not in amounts, "missing or ambiguous AAPL record match"
        )
        ex = dates[0]
        require(apple_date(r[0]) <= ex <= record <= payable, "unexpected Apple event sequence")
        amounts[ex] = Decimal(r[3].lstrip("$"))
        # Deliberately naive diagnostic. Neither interval is a settlement calendar.
        baseline = 2 if ex < date(2017, 9, 5) else 1
        n = session_id[record] - session_id[ex]
        if n != baseline:
            exceptions.append(
                {
                    "implied_ex": str(ex),
                    "record": str(record),
                    "trading_sessions": n,
                    "naive_expected": baseline,
                }
            )
    require(
        actions.keys() == splits.keys()
        and all(abs(x - actions[d]) < Decimal("0.00001") for d, x in splits.items()),
        "Apple split mismatch",
    )
    return {
        "dividends_by_record_window": differences(cash, amounts),
        "split_count": len(splits),
        "record_interval_exceptions": sorted(exceptions, key=lambda x: x["record"]),
    }


def audit(paths):
    days = session_dates(paths["cal_XNYS"])
    closes = {k: bar_window(paths[f"bars_{k}"], START, END) for k in ("spy", "aapl", "qqq")}
    expected = set(days)
    require(
        all(set(closes[k]) == expected for k in ("aapl", "spy")), "missing SPY or AAPL sessions"
    )
    with paths["qqq_map"].open(encoding="utf-8-sig", newline="") as f:
        mapping = [(date.fromisoformat(r[0]), r[1].upper()) for r in csv.reader(f)]
    gap = map_gaps([x for x in days if x >= QQQ_START], closes["qqq"], mapping)
    cash = {}
    splits = {}
    missing = {}
    for k, series in closes.items():
        cash[k], splits[k], missing[k] = extract_events(
            days, series, factor_rows(paths[f"factor_{k}"])
        )
    require(
        not splits["spy"] and not missing["spy"] and not missing["aapl"], "new event needs review"
    )
    return {
        "first_session": str(START),
        "last_session": str(END),
        "calendar_days_traded": len(days),
        "complete_series": ["SPY", "AAPL"],
        "qqq_since_19990310": gap,
        "qqq_events_without_reference_bar": missing["qqq"],
        "spy": spy_history(paths, days, cash["spy"]),
        "apple": match_apple(days, cash["aapl"], splits["aapl"], table(paths["apple_actions"])),
    }
