"""Visibility in a bounded SEC order-book sample. Presence does not imply tradability."""

import csv
from collections import Counter
from datetime import date, time

from . import calendars, identity, reading_clock
from .filings import read_member
from .sources import MB, require

FIRST = date(2019, 10, 1)
LAST = date(2019, 12, 31)
CUT = time(23, 30)


def activity(path, clock, targets):
    """Retain positive counts separately from the master security list."""
    calendars.verify_us(clock)
    days = sorted(d for d in clock if FIRST <= d <= LAST)
    require(len(days) == 64, "session scope changed")
    rows = csv.reader(read_member(path, "q4_2019_all.csv", 64 * MB))
    identity.coverage(rows, [d.strftime("%Y%m%d") for d in days])
    rows = csv.reader(read_member(path, "q4_2019_all.csv", 64 * MB))
    require(next(rows) == identity.HEADER, "input changed")
    counts = {symbol: {} for symbol in targets}
    for record in rows:
        day, kind, ticker = record[:3]
        if kind != "Stock" or ticker not in counts:
            continue
        dt = date.fromisoformat(day)
        a, b = float(record[10]), float(record[16])
        value = (int(a), int(b))
        prior = counts[ticker].setdefault(dt, value)
        require(
            value == prior and a.is_integer() and b.is_integer() and min(value) >= 0,
            "ambiguous or invalid trade fields",
        )
    return counts


def summarize(counts):
    if not counts:
        return {"status": "no_code_row"}
    last = max(counts)
    active = sorted(d for d, v in counts.items() if any(v))
    result = {
        "first_code_row": str(min(counts)),
        "last_code_row": str(last),
        "code_rows": len(counts),
        "positive_rows": len(active),
        "zero_dates": sorted(str(d) for d, v in counts.items() if not any(v)),
    }
    if not active:
        return {**result, "status": "no_positive_row"}
    end = active[-1]
    require(FIRST <= min(counts) <= end <= last <= LAST, "out-of-quarter observation")
    return {
        **result,
        "last_positive": str(end),
        "trailing_zero_rows": sum(d > end for d in counts),
        "status": "right_censored" if end == LAST else "observed",
    }


def potential_receipt(received, series, counts):
    """One review per selected session. No inference about orders at that date."""
    days = sorted(d for d, v in counts.items() if any(v))
    when = {}
    for mode, schedule in series.items():
        next_session = reading_clock.potential(schedule, received)
        if next_session is None or next_session > LAST:
            state = "outside_quarter"
        elif not days:
            state = "unobserved"
        elif next_session in days:
            state = "positive_on_next"
        elif next_session < days[-1]:
            state = "only_later_positive"
        else:
            state = "after_last_positive"
        when[mode] = {"next": str(next_session) if next_session else None, "coverage": state}
    return when


def comparison(accepted, filed, clock, counts, series):
    """Acceptance by 23:30 New York is a deliberately optimistic lower bound on data latency."""
    require(accepted.tzinfo is not None, "missing timezone")
    d = accepted.astimezone(calendars.NY).date()
    result = {
        "accepted_et": accepted.astimezone(calendars.NY).isoformat(),
        "filed": str(filed),
        "opportunities": potential_receipt(accepted, series, counts),
    }
    last = max((k for k, v in counts.items() if any(v)), default=None)
    if last is None:
        return result
    require(last in clock, "missing market session")
    op, cl = clock[last]
    result.update(
        {
            "filed_date_minus_last_positive_days": (filed - last).days,
            "accepted_date_minus_last_positive_days": (d - last).days,
            "acceptance_relative_to_last_positive": (
                "before_day"
                if d < last
                else "later_day"
                if d > last
                else "before_open"
                if accepted < op
                else "at_or_after_close"
                if accepted >= cl
                else "during_session"
            ),
        }
    )
    return result


def opportunity_summary(rows, source):
    out = {}
    for group in ("observed", "right_censored"):
        cases = [
            r[source] for r in rows.values() if r["activity"]["status"] == group and source in r
        ]
        status = Counter(r["acceptance_relative_to_last_positive"] for r in cases)
        out[group] = {
            "n": len(cases),
            "accepted": dict(status),
            "potential": {
                k: dict(Counter(r["opportunities"][k]["coverage"] for r in cases))
                for k in ("daily", "week_end", "month_end")
            },
        }
    return out


def timeline(calendar_path):
    clock = calendars.sessions(calendar_path)
    calendars.verify_us(clock)
    extended = calendars.read_sessions(calendar_path, date(2019, 9, 1), date(2020, 3, 1))
    return clock, reading_clock.timeline(sorted(extended), CUT)
