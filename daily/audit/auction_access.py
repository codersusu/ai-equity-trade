"""Order size and tick screens. No signal, assumed fills, holdings or performance."""

import json
from collections import Counter
from datetime import date
from decimal import Decimal as D
from itertools import pairwise
from statistics import median

from . import affordability, cadence, costs, markets
from .sources import ROOT, digest, require

PLAN = ROOT / "spec" / "auction_access.json"
EXTRA = ROOT / "spec" / "auction_tick.json"
CENT = D("0.01")
LEGACY = D(1) / 64
EARLY_END = date(2001, 4, 9)
CATEGORIES = ("zero", "odd", "round", "mixed")


def lot(n):
    """Distinguish no order, pure odd lot, multiple of 100 or mixed."""
    require(type(n) is int and n >= 0, "expected whole shares")
    if n == 0:
        return "zero"
    if n < 100:
        return "odd"
    return "round" if n % 100 == 0 else "mixed"


def floor_to(price, tick):
    require(price > 0 and tick > 0, "invalid grid")
    return (price // tick) * tick


def proximity(price, tick):
    """Distance to the nearest grid point. A price may fit several grids."""
    lo = floor_to(price, tick)
    return min(price - lo, lo + tick - price)


def phase(day):
    if day < date(2000, 8, 28):
        return "before_amex_phase_in"
    if day < date(2001, 1, 29):
        return "amex_phase_in"
    return "after_amex_equity_conversion"


def precision(observations):
    total = {}
    for day, price in observations:
        g = total.setdefault(phase(day), Counter())
        dist = proximity(price, LEGACY)
        g["references"] += 1
        g["exact_cent"] += price % CENT == 0
        g["exact_64th"] += dist == 0
        g["near_64th_including_exact"] += dist <= D("0.00005")
        g["cent_limit_off_64th"] += affordability.limit(price) % LEGACY != 0
    return {k: dict(v) for k, v in total.items()}


def perturbed(prices, tick, budget):
    pairs = []
    for p in prices:
        cap = floor_to(p * affordability.RESERVE, tick)
        require(cap >= CENT, "price below tick")
        alt = affordability.quantity_at_cap(cap, budget)
        pairs.append((cap != affordability.limit(p), alt, affordability.quantity(p, budget)))
    return {
        "n": len(pairs),
        "different_limit": sum(v for v, _, _ in pairs),
        "different_size": sum(a != b for _, a, b in pairs),
        "different_lot_type": sum(lot(a) != lot(b) for _, a, b in pairs),
    }


def pct_report(prices, initial, target):
    require(initial > 0 and 0 < target <= 100, "invalid account or budget")
    budget = D(initial) * target / 100
    size = Counter({c: 0 for c in CATEGORIES})
    weights = []
    lost = []
    for p in prices:
        n = affordability.quantity(p, budget)
        size[lot(n)] += 1
        weights.append(n * p * 100 / initial)
        lost.append((n % 100) * p * 100 / initial)
    require(sum(size.values()) == len(prices), "unassigned lot")
    return {
        **size,
        "median_reference_pct": str(round(median(weights), 4)) if weights else None,
        "median_pct_pt_lost_to_100_floor": str(round(median(lost), 4)) if lost else None,
        "max_pct_pt_lost_to_100_floor": str(round(max(lost), 4)) if lost else None,
    }


def panel(schedule, quotes):
    prices = [quotes[a][1] for a, b in schedule if a in quotes]
    early = [quotes[a][1] for a, b in schedule if b <= EARLY_END and a in quotes]
    screens = {}
    for initial in costs.BALANCES:
        screens[str(initial)] = {}
        for target in (50, 100):
            entry = pct_report(prices, initial, target)
            if early:
                entry["tick_diagnostic_through_2001_04_09"] = {
                    str(d): perturbed(early, D(1) / d, D(initial) * target / 100)
                    for d in (8, 16, 64)
                }
            screens[str(initial)][str(target)] = entry
    return {
        "potential_sessions": len(schedule),
        "missing_prior_close": len(schedule) - len(prices),
        "missing_bar_for_potential_session": sum(b not in quotes for _, b in schedule),
        "non_cent_closes": sum(p % CENT != 0 for p in prices),
        "by_usd_and_target_pct": screens,
    }


def audit(paths):
    spec = json.loads(PLAN.read_bytes())
    extra = json.loads(EXTRA.read_bytes())
    require(spec["id"] == extra["follows"], "tick review and original differ")
    require(
        spec["budget"]["capital_usd"] == list(costs.BALANCES)
        and spec["budget"]["target_percent"] == [50, 100],
        "size assumptions changed",
    )
    dates, _ = cadence.read_calendar(paths["cal_XNYS"])
    pairs = [(a, b) for a, b in pairwise(dates) if 2000 <= b.year <= 2021]
    lo, hi = pairs[0][0], pairs[-1][1]
    quotes = markets.daily_quotes(paths["bars_spy"], lo, hi)
    splits = markets.factor_rows(paths["factor_spy"])
    require(
        not any(
            lo <= d < hi and before != after
            for (d, _, before, _), (_, _, after, _) in pairwise(splits)
        ),
        "resolve splits first",
    )
    outcome = {}
    for start, end in spec["data"]["serve_years"]:
        samples = {name: [] for name in cadence.MODES}
        for a, b in pairs:
            if start <= b.year <= end:
                for name, active in cadence.time_keys(a, b).items():
                    if active:
                        samples[name].append((a, b))
        outcome[f"{start}_{end}"] = {k: panel(v, quotes) for k, v in samples.items()}
    return {
        "protocols": {p.name: digest(p) for p in (PLAN, EXTRA)},
        "grid_by_close_date": precision([(a, quotes[a][1]) for a, b in pairs if a in quotes]),
        "by_potential_session_date": outcome,
    }
