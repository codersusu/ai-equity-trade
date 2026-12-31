"""Cross-check seven named disruptions against daily examples. No account or fills."""

import json
from datetime import date
from decimal import Decimal
from statistics import mean

from .history import END, START, extract_events, session_dates
from .markets import daily_bars, factor_rows
from .sources import ROOT, digest, require

PLAN = ROOT / "spec" / "stress_sessions.json"


def range_pct(bar):
    return 100 * (bar[1] - bar[2]) / bar[3]


def pair(bars, prior, day, ex_dates):
    """Use only the immediately prior session, in the same historical units."""
    missing = [d.isoformat() for d in (prior, day) if d not in bars]
    if missing:
        return {"missing_bars": missing}
    if day in ex_dates:
        return {"incomparable": "corporate action"}
    o, _, low, close, _ = bars[day]
    ref = bars[prior][3]
    return {
        "open_pct": 100 * (o - ref) / ref,
        "low_pct": 100 * (low - ref) / ref,
        "close_pct": 100 * (close - ref) / ref,
        "range_pct": range_pct(bars[day]),
        "gap_le_minus_2": 100 * o <= 98 * ref,
        "low_le_minus_7": 100 * low <= 93 * ref,
    }


def compare(x, printed):
    target = Decimal(printed)
    tolerance = Decimal(1).scaleb(target.as_tuple().exponent) / 2 if "." in printed else Decimal(0)
    return {
        "example": round(float(x), 6),
        "published": printed,
        "difference": round(float(x - target), 6),
        "agrees_at_display_precision": abs(x - target) <= tolerance,
    }


def august(spec, days, series, records):
    day = date.fromisoformat(spec["date"])
    start, end = map(date.fromisoformat, spec["control"])
    targets = [d for d in days if start <= d <= end]
    spy = series["spy"]
    require(len(targets) == 20 and all(d in spy for d in targets), "incomplete control")
    require(end == days[days.index(day) - 1], "wrong control boundary")
    row = records[str(day)]["symbols"]
    control_mean = sum(Decimal(spy[d][4]) for d in targets) / len(targets)
    values = {
        "spy_primary_open_pct": row["spy"]["open_pct"],
        "spy_low_pct": row["spy"]["low_pct"],
        "spy_close_pct": row["spy"]["close_pct"],
        "spy_range_pct": row["spy"]["range_pct"],
        "spy_control_mean_range_pct": mean(range_pct(spy[d]) for d in targets),
        "spy_volume": Decimal(spy[day][4]),
        "spy_control_mean_volume": control_mean,
        "spy_volume_multiple": spy[day][4] / control_mean,
    }
    refs = spec["comparisons"]
    require(refs.keys() == values.keys(), "comparison set")
    counts = spec["nyse_sp500_opens_by_five_minutes_from_0930"]
    limit = spec["qqq_low_pct_strictly_below"]
    qqq = row["qqq"]["low_pct"]
    return {
        "control_sessions": len(targets),
        "spy": {k: compare(v, refs[k]) for k, v in values.items()},
        "qqq_low_pct": {
            "example": round(float(qqq), 6),
            "published_strictly_below": limit,
            "agrees": qqq < Decimal(limit),
        },
        "nyse_listed_sp500_counts": {
            "total": sum(counts),
            "through_0934": counts[0],
            "through_0944": sum(counts[:3]),
            "at_or_after_0945": sum(counts[3:]),
        },
    }


def summarize(records):
    pairs = [row for event in records.values() for row in event["symbols"].values()]
    usable = [row for row in pairs if "open_pct" in row]
    comparisons = {}
    for day, event in records.items():
        if day == "2010-05-06":  # Different halt rules. Only 2015 and 2020 are compared.
            continue
        spy = event["symbols"]["spy"]
        require("low_le_minus_7" in spy, "unknown SPY low")
        comparisons[day] = {
            "mwcb_1_reported": event["type"] == "mwcb_1",
            "spy_daily_low_le_minus_7": spy["low_le_minus_7"],
        }
    return {
        "symbol_days": len(pairs),
        "usable_pairs": len(usable),
        "gap_le_minus_2": sum(row["gap_le_minus_2"] for row in usable),
        "mwcb_comparison": comparisons,
    }


def audit(paths):
    spec = json.loads(PLAN.read_bytes())
    days = session_dates(paths["cal_XNYS"])
    data, ex_dates = {}, {}
    for sym in spec["symbols"]:
        quotes = daily_bars(paths[f"bars_{sym}"], START, END)
        data[sym] = quotes
        cash, splits, _ = extract_events(
            days, {day: bar[3] for day, bar in quotes.items()}, factor_rows(paths[f"factor_{sym}"])
        )
        ex_dates[sym] = set(cash) | set(splits)
    events = {}
    for stamp, kind in spec["sessions"].items():
        day = date.fromisoformat(stamp)
        index = days.index(day)
        require(index > 0, "missing prior session")
        prior = days[index - 1]
        events[stamp] = {
            "type": kind,
            "prior_session": str(prior),
            "symbols": {sym: pair(rows, prior, day, ex_dates[sym]) for sym, rows in data.items()},
        }
    comparison = august(spec["august_2015"], days, data, events)
    summary = summarize(events)
    for event in events.values():
        for row in event["symbols"].values():
            for key, value in row.items():
                if isinstance(value, Decimal):
                    row[key] = round(float(value), 6)
    return {
        "spec_sha256": digest(PLAN),
        **summary,
        "august_2015": comparison,
        "events": events,
    }
