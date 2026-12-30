"""Review opportunities and signal windows only. No prices, returns or assumed fills.

Anchor each observation at the *following* potential trading session. This avoids
silently using a terminal Friday, calendar month-end, or a date beyond the sample.
A missing bar is not evidence that the whole market was closed. This retrospective
fixture cannot prove when a closure or an opening auction was known in real time.
"""

from __future__ import annotations

import csv
from collections import Counter
from datetime import date, datetime, time, timedelta
from itertools import pairwise
from statistics import median

from .calendars import NY
from .sources import require

MODES = ("month_end", "week_end", "daily")


def read_calendar(path):
    dates = []
    early = set()
    with path.open(encoding="utf-8-sig", newline="") as src:
        reader = csv.reader(src)
        require(next(reader)[:3] == ["", "open", "close"], "missing trading clock")
        for r in reader:
            if not "1998-" <= r[0] < "2022-":
                continue
            label, start, end = [datetime.fromisoformat(x) for x in r[:3]]
            require(all(x.utcoffset() == timedelta(0) for x in (label, start, end)), "UTC required")
            d = label.date()
            op, cl = start.astimezone(NY), end.astimezone(NY)
            require(
                label.time() == time()
                and op.date() == d == cl.date()
                and d.weekday() < 5
                and op.time() == time(9, 30)
                and cl.time() in (time(13), time(16)),
                "unexpected XNYS hours, check calendar version",
            )
            if cl.time() == time(13):
                early.add(d)
            dates.append(d)
    require(
        dates == sorted(set(dates))
        and dates[0] == date(1998, 1, 2)
        and dates[-1] == date(2021, 12, 31),
        "check calendar coverage and ordering",
    )
    return dates, early


def time_keys(prior: date, potential: date):
    """Use only the previous completed close and the current session's local date."""
    require(prior < potential, "reversed dates")
    return {
        "month_end": (prior.year, prior.month) != (potential.year, potential.month),
        "week_end": prior.isocalendar()[:2] != potential.isocalendar()[:2],
        "daily": True,
    }


def month_windows(close_indices):
    """10 equally weighted month-end *levels*, versus an 11-month *return* after one skip.

    At decision time just before month T, the last available close belongs to T-1.
    The return from T-12 through T-2 needs levels at T-13 and T-2. Age zero is T-1.
    """
    require(
        len(close_indices) >= 13 and close_indices[-13:] == sorted(set(close_indices[-13:])),
        "need 13 distinct month-end observations",
    )
    last = close_indices[-1]
    return {
        "a_oldest_age_sessions": last - close_indices[-10],
        "a_mean_age_sessions": sum(last - i for i in close_indices[-10:]) / 10,
        "b_formation_sessions": close_indices[-2] - close_indices[-13],
        "b_skip_sessions": last - close_indices[-2],
    }


def delay_counts(spacings, lag):
    """Wait lag session intervals *after* an immediate sale, retry once per day at most.

    The next review replaces a changed target before the opening of the next cycle.
    Equal targets should not reset elapsed waits or retry counters.
    """
    require(lag >= 0 and spacings and min(spacings) > 0, "invalid calendar gaps")
    slots = [max(0, n - lag) for n in spacings]
    return {
        "no_buy_slot": slots.count(0),
        "one_or_two_slots": sum(0 < v < 3 for v in slots),
        "at_least_three_slots": sum(v >= 3 for v in slots),
    }


def stats(x):
    require(bool(x), "empty series")
    return [min(x), median(x), max(x)]


def schedule_summary(dates, early, sequence):
    require(
        sequence
        and sequence == sorted(set(sequence))
        and min(sequence) > 0
        and max(sequence) < len(dates),
        "invalid sequence",
    )
    prior = [dates[i - 1] for i in sequence]
    serve = [dates[i] for i in sequence]
    spaces = [b - a for a, b in pairwise(sequence)]
    overlap = [max(0, 231 - n) for n in spaces]
    natural = [(b - a).days for a, b in pairwise(serve)]
    gaps = [(b - a).days for a, b in zip(prior, serve, strict=True)]
    i = gaps.index(max(gaps))
    return {
        "observations": len(sequence),
        "first_last_signal_close": [str(prior[0]), str(prior[-1])],
        "first_last_potential_session": [str(serve[0]), str(serve[-1])],
        "checks_per_calendar_year_min_median_max": stats(
            list(Counter(d.year for d in serve).values())
        ),
        "prior_close_not_friday": sum(d.weekday() != 4 for d in prior),
        "potential_day_not_monday": sum(d.weekday() != 0 for d in serve),
        "prior_not_literal_month_end": sum((d + timedelta(days=1)).month == d.month for d in prior),
        "prior_early_close": sum(d in early for d in prior),
        "calendar_gap_more_than_three_days": sum(g > 3 for g in gaps),
        "longest_gap_example": [str(prior[i]), str(serve[i]), max(gaps)],
        "intervals": len(spaces),
        "potential_session_gaps_in_days": dict(sorted(Counter(str(n) for n in natural).items())),
        "potential_session_gaps_up_to_30_days": sum(n <= 30 for n in natural),
        "spacings_sessions": dict(sorted(Counter(str(v) for v in spaces).items())),
        "consecutive_shared_return_intervals_of_231_min_median_max": stats(overlap),
        "proxy_wait_after_sale_in_stock_sessions": {
            str(lag): delay_counts(spaces, lag) for lag in (2, 3, 4)
        },
    }


def period(dates, early, first_year, last_year):
    require(first_year <= last_year and dates == sorted(set(dates)), "invalid calendar period")
    selected = {k: [] for k in MODES}
    close_indices = []
    windows = []
    for i, (prior, day) in enumerate(pairwise(dates), start=1):
        if day.year > last_year:
            break
        keys = time_keys(prior, day)
        if keys["month_end"]:
            close_indices.append(i - 1)
        if day.year < first_year:
            continue
        for key, on in keys.items():
            if on:
                selected[key].append(i)
        if keys["month_end"]:
            windows.append(month_windows(close_indices))
    require(len(windows) == (last_year - first_year + 1) * 12, "skipped month or missing warm-up")
    simultaneous = set(selected["week_end"]) & set(selected["month_end"])
    return {
        "first_potential_session_year": first_year,
        "last_potential_session_year": last_year,
        "schedule": {k: schedule_summary(dates, early, v) for k, v in selected.items()},
        "both_week_and_month": len(simultaneous),
        "month_only": len(windows) - len(simultaneous),
        "month_windows_min_median_max": {k: stats([w[k] for w in windows]) for k in windows[0]},
        "primary_monthly_matches_both_231_and_21_sessions": sum(
            w["b_formation_sessions"] == 231 and w["b_skip_sessions"] == 21 for w in windows
        ),
    }


def audit(paths):
    dates, early = read_calendar(paths["cal_XNYS"])
    return {
        "calendar_only": True,
        "all": period(dates, early, 2000, 2021),
        "development": period(dates, early, 2000, 2011),
        "walk_forward_calendar": period(dates, early, 2012, 2021),
    }
