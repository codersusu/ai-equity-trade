"""How weekly versus daily review changes overseas opening-time feasibility.

A scenario on historical exchange calendars, not evidence that a vendor, cutoff,
broker, order type, or executable opening price existed on the historical dates.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from datetime import date, datetime, time, timedelta
from itertools import pairwise
from statistics import median

from . import cadence, calendars
from .sources import MICS, require

FIRST = date(2000, 1, 1)
STOP = date(2019, 9, 1)
BUFFER_STOP = date(2019, 9, 15)


def opportunity(closed, sequence, delivered, minutes):
    """First following open, and first open with at least the required processing time."""
    require(
        closed.utcoffset() is not None and delivered.utcoffset() is not None,
        "timezone-aware timestamps required",
    )
    require(closed <= delivered and minutes >= 0, "cut before close or negative buffer")
    earliest = bisect_right(sequence, closed)
    after = max(earliest, bisect_left(sequence, delivered + timedelta(minutes=minutes)))
    require(after < len(sequence), "calendar buffer exhausted")
    return earliest, after


def summarize(offers, opens):
    skipped = [after - first for first, after in offers]
    deferred = [(opens[j] - opens[i]).total_seconds() / 3600 for i, j in offers if j > i]
    return {
        "miss_first": len(deferred),
        "miss_more_than_one": sum(d > 1 for d in skipped),
        "distinct_feasible_opens": len({j for _, j in offers}),
        "median_extra_hours_if_deferred": round(median(deferred), 2) if deferred else None,
        "max_extra_hours_if_deferred": max(deferred, default=None),
    }


def period_guard(d, mode):
    """Wait for a fixed wall clock without anticipating unexpected US closures.

    For a calendar month allow weekend end dates, so in UTC+ markets a
    first-of-month opening may still be earlier than this New York time.
    """
    day = d + timedelta(days=1)
    if mode == "week_end":
        day = d + timedelta(days=5 - d.weekday())  # Saturday following the last NY business day
    elif mode == "month_end":
        day = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    else:
        require(mode == "daily", "invalid review mode")
    return datetime.combine(day, time(), calendars.NY)


def delay_context(pairs, sample, opens):
    def counts(values):
        return {
            key: sum(d.weekday() == j for d in values)
            for j, key in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri"))
        }

    deferred = [(d, i, j) for (i, j), (d, _) in zip(pairs, sample, strict=True) if j > i]
    result = {
        "all_by_us_weekday": counts([d for d, _ in sample]),
        "deferred_by_us_weekday": counts([d for d, _, _ in deferred]),
    }
    if deferred:
        d, i, j = max(deferred, key=lambda row: opens[row[2]] - opens[row[1]])
        result["longest_example"] = {
            "us_close_date": str(d),
            "first_open_utc": opens[i].isoformat(),
            "delayed_open_utc": opens[j].isoformat(),
        }
    return result


def for_market(us, local):
    opens = sorted(t[0] for t in local.values())
    require(len(set(opens)) == len(opens) and opens, "bad opening schedule")
    rows = {k: [] for k in cadence.MODES}
    for d, following in pairwise(sorted(us)):
        if not FIRST <= d < STOP:
            continue
        cl = us[d][1]
        local_close = cl.astimezone(calendars.NY)
        require(
            local_close.date() == d and local_close.time() in {time(13), time(16)},
            "US close shifted",
        )
        for key, include in cadence.time_keys(d, following).items():
            if include:
                rows[key].append((d, cl))
    result = {}
    for mode, sample in rows.items():
        natural = {bisect_right(opens, cl) for _, cl in sample}
        require(sample and max(natural) < len(opens), "no common sample")
        stats = {"us_reviews": len(sample), "natural_distinct_opens": len(natural)}
        for hr, minutes in ((17, 30), (17, 60), (23, 30)):
            pairs = [
                opportunity(cl, opens, datetime.combine(d, time(hr, 30), calendars.NY), minutes)
                for d, cl in sample
            ]
            stats[f"{hr}:30_plus_{minutes}m"] = summarize(pairs, opens)
            if hr == 23:
                stats["late_clock_context"] = delay_context(pairs, sample, opens)
                # Equivalent to selecting the latest completed observation at
                # Saturday NY 00:00 or the following month NY 00:00.
                guarded = [opportunity(cl, opens, period_guard(d, mode), 0) for d, cl in sample]
                stats["period_guard"] = summarize(guarded, opens)
                require(
                    all(g[1] >= p[1] for g, p in zip(guarded, pairs, strict=True)),
                    "timing guard moved an opening earlier",
                )

        result[mode] = stats
    return result


def audit(paths):
    data = {s: calendars.read_sessions(paths[f"cal_{s}"], FIRST, BUFFER_STOP) for s in MICS}
    for labels in data.values():
        require(min(labels) <= date(2000, 1, 7) and max(labels) > STOP, "short clock file")
    complete = cadence.read_calendar(paths["cal_XNYS"])[0]
    us = data["XNYS"]
    require([d for d in complete if FIRST <= d < BUFFER_STOP] == list(us), "US review dates differ")
    result = {k: for_market(us, sched) for k, sched in data.items()}
    for stats in result.values():
        require(stats["month_end"]["us_reviews"] == 236, "incomplete review months")
    return {
        "us_close_first": str(min(us)),
        "us_close_last": str(max(d for d in us if d < STOP)),
        "markets": result,
    }
