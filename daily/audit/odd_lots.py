"""A conditional arithmetic example for a Japanese one-share execution channel.

Apply *current illustrative requirements* to one historical price distribution.
No account, contemporaneous eligibility, sale, fill, or limit price is inferred.
All calculations are in yen. See the Monex and JPX rule links in DATA.md.
"""

from __future__ import annotations

from bisect import bisect_right
from datetime import datetime, time, timedelta
from decimal import Decimal as D
from statistics import median
from zoneinfo import ZoneInfo

from . import calendars
from .costs import BALANCES
from .holdings import SLOTS
from .sources import require

TOKYO = ZoneInfo("Asia/Tokyo")


def ordinary_width(price):
    """Ordinary bands only. Excludes special quotes, adjustments and widened limits."""
    require(price > 0, "invalid reference price")
    if price < 1000:
        return D((30, 50, 80, 100, 150)[bisect_right((100, 200, 500, 700), price)])
    if price >= 50000000:
        return D(10000000)
    step = 1000
    while price >= step * 10:
        step *= 10
    ix = bisect_right((step * 3 // 2, step * 2, step * 3, step * 5, step * 7), price)
    return D(step * (3, 4, 5, 7, 10, 15)[ix] // 10)


def sale_fee(value):
    """Unrounded ordinary-account illustration, not an invoice or NISA treatment."""
    require(value > 0, "expected positive sale amount")
    return min(value, max(D(52), D("0.0055") * value))


def capacity(price, balance):
    require(price > 0 and balance > 0, "invalid example")
    # Keep full precision: number * reservation * 30 <= total yen budget.
    reserve = price + ordinary_width(price)
    quantity = int(balance // (reserve * SLOTS))
    cap = min(99, quantity)
    return int(balance // (price * SLOTS)), quantity, cap * price


def by_capital(lots, conversion, usd):
    balance = conversion * usd
    rows = [capacity(p / 100, balance) for p in lots]
    amounts = [v for _, _, v in rows]
    nonzero = [x for x in amounts if x]
    charges = [10000 * sale_fee(v) / v for v in nonzero]
    require(nonzero, "no modeled positive lots")
    return {
        "one_share_at_reference_too_large": sum(a == 0 for a, b, v in rows),
        "one_share_with_reservation_too_large": sum(b == 0 for a, b, v in rows),
        "lost_to_reservation": sum(a > 0 and b == 0 for a, b, v in rows),
        "would_need_whole_lot_route": sum(b >= 100 for a, b, v in rows),
        "positive_single_order_examples": len(nonzero),
        "median_reference_slot_pct_including_zero": str(
            round(100 * median(amounts) * SLOTS / balance, 3)
        ),
        "median_sell_charge_bp_positive": str(round(median(charges), 3)),
        "above_55bp_on_positive": sum(c > D(55) for c in charges),
        "fee_reaches_sale_value": sum(sale_fee(v) == v for v in nonzero),
    }


def order_clock(us, tokyo):
    """Can a NY close reach the broker cutoff for the first following Tokyo session?"""
    calendars.verify_us(us)
    openings = sorted(t[0] for t in tokyo.values())
    require(all(op.astimezone(TOKYO).time() == time(9) for op in openings), "expected 09:00 JST")
    result = {}
    for cohort in ("daily", "week", "month"):
        sample = []
        days = sorted(us)
        for i, d in enumerate(days):
            if d >= calendars.CUT:
                break
            nxt = days[i + 1]
            if cohort == "week" and d.isocalendar()[:2] == nxt.isocalendar()[:2]:
                continue
            if cohort == "month" and d.month == nxt.month:
                continue
            j = bisect_right(openings, us[d][1])
            require(j < len(openings), "Tokyo session missing")
            local_date = openings[j].astimezone(TOKYO).date()
            sample.append((d, datetime.combine(local_date, time(11, 30), TOKYO)))
        periods = {}
        for hour in (17, 23):
            leads = [(cut - datetime.combine(d, time(hour, 30), calendars.NY)) for d, cut in sample]
            periods[f"{hour}:30"] = {
                "min_minutes_to_cutoff": int(min(leads).total_seconds() // 60),
                "miss_with_30m_lead": sum(g < timedelta(minutes=30) for g in leads),
            }
        result[cohort] = {
            "us_reviews": len(sample),
            "distinct_target_sessions": len({t for _, t in sample}),
            "et_update": periods,
        }
    return result


def audit(lots, conversion, paths):
    require(lots and min(lots) > 0 and conversion > 0, "invalid inputs")
    return {
        "scope": "current-rule sensitivity on December 2019 TSE prices, not historical eligibility",
        "price_count": len(lots),
        "slot_count": SLOTS,
        "maximum_shares_one_odd_order": 99,
        "by_usd": {str(v): by_capital(lots, conversion, v) for v in BALANCES},
        "clock": order_clock(
            calendars.sessions(paths["cal_XNYS"]), calendars.sessions(paths["cal_XTKS"])
        ),
    }
