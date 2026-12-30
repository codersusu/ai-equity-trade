"""Market-clock feasibility only. exchange_calendars test fixtures are not live schedules."""

from __future__ import annotations

import csv
from bisect import bisect_right
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .sources import MICS, require

NY = ZoneInfo("America/New_York")
CUT = date(2019, 9, 1)
# Full-day and early closures in NYSE Group's public 2019 announcement.
US_CLOSED = {
    date.fromisoformat(f"2019-{s}")
    for s in ("01-01", "01-21", "02-18", "04-19", "05-27", "07-04", "09-02", "11-28", "12-25")
}
EARLY = {date.fromisoformat(s) for s in ("2019-07-03", "2019-11-29", "2019-12-24")}


def sessions(path):
    events = read_sessions(path, date(2019, 1, 1), date(2020, 1, 1))
    require(min(events).month == 1 and max(events).month >= 9, "no common window plus buffer")
    return events


def read_sessions(path, first, stop):
    events = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = csv.reader(f)
        require(next(rows) == ["", "open", "close", "break_start", "break_end"], "calendar header")
        for r in rows:
            if not first.isoformat() <= r[0][:10] < stop.isoformat():
                continue
            stamp, start, end = [datetime.fromisoformat(s) for s in r[:3]]
            day = stamp.date()
            require(all(t.utcoffset() == timedelta(0) for t in (stamp, start, end)), "UTC required")
            require(
                day not in events and start < end and abs(start - stamp) < timedelta(days=1),
                "session",
            )
            if r[3] or r[4]:
                a, b = (datetime.fromisoformat(s) for s in r[3:])
                require(start < a < b < end, "session break")
            events[day] = (start, end)
    require(events and list(events) == sorted(events), "empty or non-chronological calendar")
    return events


def verify_us(events):
    days = {date(2019, 1, 1) + timedelta(days=i) for i in range(365)}
    require({d for d in days if d.weekday() < 5} - US_CLOSED == events.keys(), "US calendar")
    for d, (op, cl) in events.items():
        end = time(13 if d in EARLY else 16)
        require(
            op == datetime.combine(d, time(9, 30), NY) and cl == datetime.combine(d, end, NY),
            "US daylight saving time or early close",
        )
    return set(events)


def compare(us, other):
    """One observation per US close, not one order. Several can target the same open."""
    us_days = {d for d in us if d < CUT}
    local_days = {d for d in other if d < CUT}
    openings = sorted(op for op, _ in other.values())
    require(len(set(openings)) == len(openings), "duplicate open timestamp")
    gaps = {17: [], 23: []}
    target = set()
    for day in sorted(us_days):
        k = bisect_right(openings, us[day][1])
        require(k < len(openings), "next market open outside fixture")
        target.add(openings[k])
        for h, outcomes in gaps.items():
            release = datetime.combine(day, time(h, 30), NY)
            outcomes.append((openings[k] - release).total_seconds() / 60)
    return {
        "last_observed_label_2019": str(max(other)),
        "local_labels_jan_aug": len(local_days),
        "local_only_labels": len(local_days - us_days),
        "us_only_labels": len(us_days - local_days),
        "distinct_target_opens": len(target),
        "assumed_data_cuts_et": {
            f"{h}:30": {
                "minimum_minutes_until_open": int(min(lst)),
                "too_late_for_30m_lead": sum(v < 30 for v in lst),
                "too_late_for_60m_lead": sum(v < 60 for v in lst),
            }
            for h, lst in gaps.items()
        },
    }


def audit(paths):
    data = {s: sessions(paths[f"cal_{s}"]) for s in MICS}
    us = data["XNYS"]
    verify_us(us)
    return {
        "us_signal_dates_jan_aug_2019": sum(d < CUT for d in us),
        "ny_early_closes": sorted(map(str, EARLY)),
        "tokyo_sessions_2019": len(data["XTKS"]),
        "schedules": {s: compare(us, x) for s, x in data.items()},
    }
