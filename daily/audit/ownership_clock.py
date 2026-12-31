"""Timing of ownership reports, before any securities, returns or orders are modeled."""

import csv
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import UTC, date, time, timedelta
from itertools import pairwise
from statistics import median

from .cadence import MODES, time_keys
from .calendars import NY, read_sessions
from .filings import read_member
from .identity import HEADER
from .ownership_frame import stamp
from .sources import MB, require


def dates(files):
    return read_sessions(files["cal_XNYS"], date(1998, 1, 1), date(2020, 3, 1))


def schedule(sessions):
    """Build paired decision and first following session labels, no price data."""
    require(sorted(set(sessions)) == sessions, "session order")
    slots = {mode: [] for mode in MODES}
    for d, nxt in pairwise(sessions):
        for key, ok in time_keys(d, nxt).items():
            if ok:
                slots[key].append(d)
    return slots


def target(sessions, slots, filed, delayed):
    ready = bisect_right(sessions, filed) if delayed else bisect_left(sessions, filed)
    require(ready < len(sessions), "time buffer required")
    rank = bisect_left(slots, sessions[ready])
    require(rank < len(slots), "no later review date")
    check = slots[rank]
    following = bisect_right(sessions, check)
    require(following < len(sessions), "missing next open date")
    return check, sessions[following]


def after(sessions, first, last):
    """Number of session dates in (first, last], even for nontrading first dates."""
    require(sessions[0] <= first <= last <= sessions[-1], "dates outside calendar")
    return bisect_right(sessions, last) - bisect_right(sessions, first)


def profile(values):
    values = sorted(values)
    n = len(values)
    if not n:
        return {"count": 0}
    return {
        "count": n,
        "one": values.count(1),
        "at_most_five": bisect_right(values, 5),
        "at_most_ten": bisect_right(values, 10),
        "median": median(values),
        "p90": values[(9 * n - 1) // 10],
        "maximum": values[-1],
    }


def combine(pairs):
    """Count distinct reporters, not the number of lines or reports in a bucket."""
    return {
        "issuer_reviews": len(pairs),
        "with_multiple_reports": sum(len(v) >= 2 for v in pairs.values()),
        "with_multiple_owners": sum(len(set(v)) >= 2 for v in pairs.values()),
        "with_one_repeated_owner_only": sum(
            len(v) > 1 and len(set(v)) == 1 for v in pairs.values()
        ),
        "review_days_with_any": len({d for _, d in pairs}),
        "distinct_issuers": len({issuer for issuer, _ in pairs}),
    }


def alignment(sessions, slots, items, delayed):
    pairs = defaultdict(list)
    shortest = []
    longest = []
    waits = []
    for first, last, filed, issuer, owner in items:
        check, opening = target(sessions, slots, filed, delayed)
        shortest.append(after(sessions, last, opening))
        longest.append(after(sessions, first, opening))
        waits.append(after(sessions, filed, opening))
        pairs[issuer, check].append(owner)
    return {
        "from_latest": profile(shortest),
        "from_earliest": profile(longest),
        "from_filing": profile(waits),
        "grouping": combine(pairs),
    }


def stock_match(files, reports, selected):
    rows = csv.reader(read_member(files["midas_2019q4"], "q4_2019_all.csv", 64 * MB))
    require(next(rows) == HEADER, "unexpected MIDAS columns")
    keys = {
        a: (
            stamp(reports[a]["FILING_DATE"]).strftime("%Y%m%d"),
            reports[a]["ISSUERTRADINGSYMBOL"].strip().upper(),
        )
        for a in selected
    }
    counts = Counter(dict.fromkeys(keys.values(), 0))
    dates_seen = set()
    for r in rows:
        if r[1] != "Stock":
            continue
        dates_seen.add(r[0])
        key = r[0], r[2].strip().upper()
        if key in counts:
            counts[key] += 1
    mapping = defaultdict(set)
    stats = Counter()
    for a, (day, symbol) in keys.items():
        n = counts[day, symbol]
        if day not in dates_seen:
            state = "no_stock_date"
        elif not symbol:
            state = "no_symbol"
        elif n == 0:
            state = "absent"
        elif n > 1:
            state = "multiple"
        else:
            state = "single"
        stats[state] += 1
        if n > 0:
            mapping[day, symbol].add(int(reports[a]["ISSUERCIK"]))
    return {
        "stock_on_filing_date": dict(stats),
        "matched_symbol_days_with_multiple_selected_issuer_ciks": sum(
            len(s) > 1 for s in mapping.values()
        ),
    }


def audit_clock(files, reports, people, selected):
    calendar = dates(files)
    sessions = list(calendar)
    rules = schedule(sessions)
    counts = Counter()
    items = []
    lags = []
    for a, rows in selected.items():
        r = reports[a]
        trades = {stamp(x["TRANS_DATE"]) for x in rows}
        filed = stamp(r["FILING_DATE"])
        first, last = min(trades), max(trades)
        counts["has_off_session_transaction"] += any(t not in calendar for t in trades)
        counts["latest_off_session"] += last not in calendar
        counts["filing_off_session"] += filed not in calendar
        counts["several_trade_dates"] += first != last
        counts["multiple_selected_rows"] += len(rows) > 1
        counts["period_label_not_latest"] += stamp(r["PERIOD_OF_REPORT"]) != last
        counts["has_late_flag"] += any(t["TRANS_TIMELINESS"] == "L" for t in rows)
        counts["has_deemed_date"] += any(t["DEEMED_EXECUTION_DATE"] for t in rows)
        if last > filed:
            counts["reported_after_filing"] += 1
            continue
        if first < sessions[0]:
            counts["before_calendar"] += 1
            continue
        lags.append(after(sessions, last, filed))
        items.append((first, last, filed, int(r["ISSUERCIK"]), people[a][0][0]))
    return {
        "all_selected": len(selected),
        "quality": dict(counts),
        "latest_to_filing": {
            **profile(lags),
            "zero": lags.count(0),
            "at_most_two": sum(x <= 2 for x in lags),
        },
        "decision_schedules": {
            label: {k: alignment(sessions, slots, items, delayed) for k, slots in rules.items()}
            for label, delayed in (("file_date", False), ("one_session_later", True))
        },
        "symbol_only": stock_match(files, reports, selected),
    }


def extra_wait(sessions, slots, filed, accepted, cutoff, delay):
    """Extra opening opportunities lost if processing crosses a review cutoff."""

    require(accepted.tzinfo is not None and delay >= 0, "use a zoned receipt and nonnegative delay")
    _, original = target(sessions, slots, filed, False)
    ready = (accepted.astimezone(UTC) + timedelta(minutes=delay)).astimezone(NY)
    d = ready.date() + timedelta(days=int(ready.time() > cutoff))
    _, revised = target(sessions, slots, d, False)
    return after(sessions, original, revised)


def shifted(delays):
    late = [n for n in delays if n > 0]
    return {
        "filings": len(delays),
        "later": len(late),
        "median_extra_if_late": median(late) if late else None,
        "maximum_extra": max(delays, default=None),
    }


def cutoffs(sessions, observations):

    groups = schedule(sessions)
    out = {}
    for cutoff in (time(17, 30), time(22), time(23, 30)):
        for delay in (0, 60):
            rates = {}
            for mode, slots in groups.items():
                months = defaultdict(list)
                for filed, at in observations:
                    extra = extra_wait(sessions, slots, filed, at, cutoff, delay)
                    months[filed.strftime("%Y-%m")].append(extra)
                rates[mode] = {
                    "summary": shifted([x for waits in months.values() for x in waits]),
                    "by_filing_month": {k: shifted(v) for k, v in months.items()},
                }
            out[f"{cutoff:%H:%M}+{delay}min_lag"] = rates
    return out
