"""Descriptive statistics over already published figures. No market data or strategies."""

from collections import Counter
from decimal import Decimal as D
from decimal import localcontext
from math import prod
from statistics import median

from .sources import require

HORIZONS = (1, 5, 10)
HALF_BP = D("0.00005")
HALF = D("0.5")
ONE = D(1)


def percentile(values, rank):
    """Upper quantiles use the ceiling rank, not linear interpolation."""
    require(values and 0 < rank <= 100, "empty sample or invalid percentile")
    return sorted(values)[(rank * len(values) + 99) // 100 - 1]


def describe(values):
    if not values:
        return {"n": 0}
    require(all(v.is_finite() for v in values), "nonfinite rate")
    return {
        "n": len(values),
        "at_or_below_minus_one": sum(v <= -1 for v in values),
        "at_least_50pct": sum(v >= HALF for v in values),
        "at_least_100pct": sum(v >= ONE for v in values),
        "min": str(min(values)),
        "median": str(median(values)),
        "p95": str(percentile(values, 95)),
        "p99": str(percentile(values, 99)),
        "max": str(max(values)),
    }


def interval_check(facts, ten):
    """Check intervals in terminal-wealth units. Never reconstruct missing observations."""
    if ten is None or len(facts) != 10 or any(item is None for item in facts):
        return "missing"
    if min([v.precision for v in facts] + [ten.precision]) < 4:
        return "coarse_precision"
    if min([v.value for v in facts] + [ten.value]) <= HALF_BP - 1:
        return "nonpositive_lower_wealth"
    with localcontext() as ctx:
        ctx.prec = 220
        lower = prod(1 + v.value - HALF_BP for v in facts)
        upper = prod(1 + v.value + HALF_BP for v in facts)
        if lower > (1 + ten.value + HALF_BP) ** 10:
            return "bars_higher"
        if upper < (1 + ten.value - HALF_BP) ** 10:
            return "bars_lower"
        return "overlap"


def status(r, end):
    return interval_check([r.bars.get(y) for y in range(end - 9, end + 1)], r.items.get(10))


def request_cases(records):
    """Select on reported numbers alone. Ties resolve by stable series key."""
    pool = [r for r in records if 1 in r.comparator]
    cases = {}
    for group, rows, ranks in (("all", records, 3), ("sp", pool, 1)):
        ten = sorted(
            (r for r in rows if 10 in r.items), key=lambda r: (-r.items[10].value, r.series)
        )
        require(len(ten) >= ranks, "missing required horizon")
        for i in range(ranks):
            cases[f"{group}_ten_high_{i + 1}"] = (ten[i], 10)
        mid = median(r.items[10].value for r in ten)
        cases[group + "_ten_median"] = (
            min(ten, key=lambda r: (abs(r.items[10].value - mid), r.series)),
            10,
        )
        cases[group + "_one_near_half"] = (
            min(rows, key=lambda r: (abs(r.items[1].value - HALF), r.series)),
            1,
        )
    cases["all_one_high"] = (min(records, key=lambda r: (-r.items[1].value, r.series)), 1)
    return cases


def summarize(group, end):
    common = [r for r in group if all(h in r.items for h in HORIZONS)]

    def report(g):
        return {str(h): describe([r.items[h].value for r in g if h in r.items]) for h in HORIZONS}

    all_share_classes = [r.peers[10] for r in group if r.peers[10]]
    return {
        "available": report(group),
        "common_class": report(common),
        "same_end_joint_thresholds": {
            str(k): {
                str(h): sum(r.items[1].value >= k and r.items[h].value >= k for r in common)
                for h in HORIZONS
            }
            for k in (HALF, ONE)
        },
        "ten_year_class_sensitivity": {
            "series_with_any_class": len(all_share_classes),
            "classes": sum(map(len, all_share_classes)),
            "any_class": describe([max(v) for v in all_share_classes]),
            "all_classes": describe([min(v) for v in all_share_classes]),
        },
        "matched_ten_year_bar_intervals": dict(
            Counter(status(r, end) for r in group if 10 in r.items)
        ),
        "ten_year_with_matching_ddate": sum(
            r.items[10].end_label == str(end) + "1231" for r in group if 10 in r.items
        ),
    }


def comparison(records, end):
    sub = [r for r in records if 1 in r.comparator]
    return {
        "all": summarize(records, end),
        "sp_measure": summarize(sub, end),
        "reported_index_measures": {
            str(h): describe([r.comparator[h] for r in sub if h in r.comparator]) for h in HORIZONS
        },
    }


def additional(records):
    """Post-review investigation only. Preserve every primary number."""
    ten = [r for r in records if 10 in r.items]
    cases = {"low_ten": (min(ten, key=lambda r: (r.items[10].value, r.series)), 10)}
    high = sorted(
        (r for r in records if 5 in r.items and r.items[5].value >= HALF), key=lambda r: r.series
    )
    for i, r in enumerate(high, 1):
        cases["high_five_" + str(i)] = (r, 5)
    for h in (1, 10):
        sample = [r for r in records if 1 in r.comparator and h in r.comparator]
        low = min(sample, key=lambda r: (r.comparator[h], r.series))
        top = min(sample, key=lambda r: (-r.comparator[h], r.series))
        if h == 1 or top.comparator[h] - low.comparator[h] > D("0.0025"):
            cases[f"index_{h}_low"] = (low, h)
            cases[f"index_{h}_high"] = (top, h)
    return cases
