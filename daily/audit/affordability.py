"""Price grids and gap counts, without trading rules, fills or a wealth path."""

from datetime import date
from decimal import ROUND_FLOOR
from decimal import Decimal as D
from itertools import pairwise
from statistics import median

from . import costs, history, markets
from .sources import require

CENT = D("0.01")
RESERVE = D("1.02")
FRICTION = D("0.0005")


def floor_cent(price):
    return price.quantize(CENT, rounding=ROUND_FLOOR)


def limit(reference):
    require(reference >= CENT, "invalid reference quote")
    return floor_cent(reference * RESERVE)


def cash_needed(qty, cap):
    require(isinstance(qty, int) and qty >= 0 and cap >= CENT, "invalid budget inputs")
    if qty == 0:
        return D(0)
    return qty * cap * (1 + FRICTION) + costs.commission(qty, cap)


def quantity(reference, budget):
    """The following open must not be a sizing input. Fees come out of the same budget."""
    return quantity_at_cap(limit(reference), budget)


def quantity_at_cap(cap, budget):
    require(budget >= 0 and cap >= CENT, "invalid budget or cap")
    lo, hi = 0, int(budget // cap) + 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if cash_needed(mid, cap) <= budget:
            lo = mid
        else:
            hi = mid
    return lo


def stats(values):
    require(values, "no observations")
    return [str(x.quantize(D("0.0001"))) for x in (min(values), median(values), max(values))]


def grid(prices, balance, target_pct):
    """Every observation is a fresh, independent budget at a closing reference price."""
    require(balance > 0 and 0 < target_pct <= 100, "invalid independent budget")
    budget = D(balance) * target_pct / 100
    quantities = [quantity(close, budget) for close in prices]
    weights = [q * close * 100 / balance for q, close in zip(quantities, prices, strict=True)]
    return {
        "target_pct": target_pct,
        "reference_notional_pct_of_capital_min_median_max": stats(weights),
        "shares_min_max": [min(quantities), max(quantities)],
        "zero_shares": quantities.count(0),
        "fewer_shares_than_simple_floor": sum(
            q < budget // price for q, price in zip(quantities, prices, strict=True)
        ),
    }


def gap_summary(pairs):
    """A raw open outside the limit is a warning. A price inside is not proof of a fill."""
    groups = {"above_limit": 0, "at_limit": 0, "at_least_two_pct_lower": 0}
    for ref, next_open in pairs:
        require(next_open > 0, "missing opening observation")
        cap = limit(ref)
        groups["above_limit"] += int(next_open > cap)
        groups["at_limit"] += int(next_open == cap)
        groups["at_least_two_pct_lower"] += int(next_open <= ref * D("0.98"))
    return {"pairs": len(pairs), **groups}


def audit(paths):
    start, end = date(2018, 12, 31), date(2021, 1, 4)
    days = [d for d in history.session_dates(paths["cal_XNYS"]) if start <= d <= end]
    quotes = markets.daily_quotes(paths["bars_spy"], start, end)
    require(
        days and days[0] == start and days[-1] == end and set(days) == quotes.keys(),
        "SPY adjacent sessions",
    )
    require(
        all(v == floor_cent(v) for pair in quotes.values() for v in pair), "check tick assumption"
    )
    factors = markets.factor_rows(paths["factor_spy"])
    require(
        not any(start <= d < end and x != y for (d, _, x, _), (_, _, y, _) in pairwise(factors)),
        "account for split before comparing raw prices",
    )
    ends = [(a, b) for a, b in pairwise(days) if a.month != b.month and a.year in (2019, 2020)]
    require(len(ends) == 24, "monthly count")
    prices = [quotes[a][1] for a, _ in ends]
    return {
        "cap_bp_above_prior_close": 200,
        "other_bp_reserved": 5,
        "whole_share_grids": {
            str(b): {str(t): grid(prices, b, t) for t in (50, 100)} for b in costs.BALANCES
        },
        "one_share_pct_of_1000_min_median_max": stats([p / 10 for p in prices]),
        "raw_close_to_next_raw_open_by_open_year": {
            str(y): gap_summary(
                [(quotes[a][1], quotes[b][0]) for a, b in pairwise(days) if b.year == y]
            )
            for y in (2019, 2020)
        },
        "raw_month_end_close_to_next_raw_open_by_close_window": gap_summary(
            [(quotes[a][1], quotes[b][0]) for a, b in ends]
        ),
    }
