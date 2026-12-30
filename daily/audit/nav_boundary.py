"""Independent SPY entitlement event ledger and two post hoc boundary diagnostics.

The hindsight function is an incorrect calculation by construction. It only
tests whether subsequent prices could explain a discrepancy in a printed table.
Never supply a future valuation to the regular account or signal code.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal as D

from . import nav_check as base
from .history import session_dates
from .sources import ROOT, digest, require

PLAN = ROOT / "spec" / "nav_boundary.json"


def replay(start, end, marks, nav, events, *, carry=False, side=0):
    """Single initial fractional unit, no order model. Ex precedes pay on the same day."""
    require(start < end and side in (-1, 0, 1), "unexpected dates or bounds")
    require(not side or not carry, "carry diagnostic uses point valuations")
    half = side * D("0.005")
    delta = side * D("0.0000005")
    start_nav = marks[0] - half
    final_nav = marks[1] + half
    require(min(start_nav, final_nav) > 0, "invalid boundary valuation")
    units = D(1)
    pending = {}
    queue = []
    for ex, (pay, d) in events.items():
        require(d > 0 and ex <= pay, "invalid event chronology")
        if ex <= start:
            if not (carry and pay > start):
                continue
            pending[ex] = d
            start_nav += d
        elif ex <= end:
            queue.append((ex, 0, ex))
        else:
            continue
        if pay <= end:
            queue.append((pay, 1, ex))
    for day, action, ex in sorted(queue):
        if action == 0:
            pending[ex] = units * (events[ex][1] + delta)
        else:
            require(day in nav and nav[day] > half, "NAV missing on payment date")
            units += pending.pop(ex) / (nav[day] - half)
    return units * final_nav + sum(pending.values()), start_nav, pending


def hindsight_gap(ending, opening, pending, events, beyond, closing_nav, reported):
    """Move actual next-period NAV back, deliberately violating the information cutoff."""
    require(len(pending) == 1, "one terminal distribution expected")
    ex, amount = next(iter(pending.items()))
    pay = events[ex][0]
    require(pay in beyond and beyond[pay] > 0, "missing follow-up valuation")
    invalid_value = ending - amount + amount * closing_nav / beyond[pay]
    return (invalid_value / opening - 1) * 10000 - reported


def check_dates(start, end, marks, nav, events, reported, expected):
    total = hits = wide = 0
    for day in sorted(nav):
        if not base.RECORD < day <= end:
            continue
        total += 1
        modified = {**events, base.FLAG: (day, events[base.FLAG][1])}
        gaps = []
        for side in (-1, 0, 1):
            value, cost, _ = replay(start, end, marks, nav, modified, side=side)
            gaps.append((value / cost - 1) * 10000 - reported)
        hits += abs(gaps[1]) <= D("0.5")
        wide += gaps[0] <= D("0.5") and gaps[2] >= D("-0.5")
    require(
        (total, hits, wide)
        == (
            expected["considered"],
            expected["within_annual_display"],
            expected["within_enlarged_bounds"],
        ),
        "candidate date mismatch",
    )
    return total


def challenge(nav, events, record):
    start, end = map(date.fromisoformat, (record["start_session"], record["end_session"]))
    require((end.month, end.year) in {(9, y) for y in base.YEARS}, "outside development years")
    past = {d: v for d, v in nav.items() if start < d <= end}
    beyond = {d: v for d, v in nav.items() if end < d <= date(end.year, 10, 31)}
    r = record["annual_table"]
    reported = r["reported_bp"]
    out = {}
    for name, pair in (
        ("sponsor", (nav[start], nav[end])),
        ("highlights", (D(r["start"]), D(r["end"]))),
    ):
        v, c, pending = replay(start, end, pair, past, events)
        vc, cc, _ = replay(start, end, pair, past, events, carry=True)
        gap = (v / c - 1) * 10000 - reported
        opening = (vc / cc - 1) * 10000 - reported
        invalid = hindsight_gap(v, c, pending, events, beyond, pair[1], reported)
        require(
            float(round(gap, 2)) == record[name][base.METHODS[0]]["difference_bp"],
            "entitlement account differs from product",
        )
        out[name] = {
            "event_account_gap_bp": float(round(gap, 2)),
            "opening_carry_gap_bp": float(round(opening, 2)),
            "invalid_hindsight_gap_bp": float(round(invalid, 2)),
        }
        if end.year == 2006:
            out[name]["rechecked_candidate_dates"] = check_dates(
                start, end, pair, past, events, reported, record[name]["alternative_dates"]
            )
    return out


def audit(paths, first):
    days = [
        t for t in session_dates(paths["cal_XNYS"]) if date(2004, 9, 30) <= t <= date(2011, 10, 31)
    ]
    nav, events = base.series(paths, days)
    hypothetical = {**events, base.FLAG: (base.ASSUMED, events[base.FLAG][1])}
    return {
        "plan_sha256": digest(PLAN),
        "classification": "post hoc checks, next-period NAV prohibited for account decisions",
        "fiscal": {k: challenge(nav, hypothetical, r) for k, r in first["fiscal"].items()},
    }
