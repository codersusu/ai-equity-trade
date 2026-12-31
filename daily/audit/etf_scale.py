"""Independent order budgets versus delayed data on two same-index ETFs. No trade path."""

import argparse
import json
from decimal import Decimal as D
from itertools import pairwise
from statistics import median

from . import affordability as sizing
from . import costs
from . import etf_observations as obs
from .sources import digest, require

TRAIL = 20


def rounded(value):
    return float(round(value, 6))


def center(values):
    data = list(values)
    return rounded(median(data)) if data else None


def activity_stats(series, days):
    rows = [series[t] for t in days if series.get(t) is not None]
    odd, nt, small, volume = (sum(row[i] for row in rows) for i in range(4))
    return {
        "no_record": sum(d not in series for d in days),
        "incomplete": sum(d in series and series[d] is None for d in days),
        "complete": len(rows),
        "zero_trade_days": sum(r[1] == 0 for r in rows),
        "zero_volume_days": sum(r[-1] == 0 for r in rows),
        "median_covered_daily_shares": center(D(r[-1]) for r in rows),
        "aggregate_odd_by_messages_pct": rounded(D(100) * odd / nt) if nt else None,
        "aggregate_odd_by_shares_pct": rounded(D(100) * small / volume) if volume else None,
    }


def prior_volume(days, activity):
    """Previous 20 *other* sessions, no filling or skipping unavailable records."""
    avgs = {}
    for i in range(TRAIL, len(days)):
        prior = [activity.get(t) for t in days[i - TRAIL : i]]
        if any(s is None for s in prior):
            continue
        total = sum(v[-1] for v in prior)
        if total > 0:
            avgs[days[i]] = D(total) / TRAIL
    return avgs


def discrepancy(prices, base, days):
    diffs = [(prices[t] - base[t]) * 10000 / base[t] for t in days]
    return {
        "observations": len(diffs),
        "same_amount": diffs.count(0),
        "median_signed_bp": center(diffs),
        "median_absolute_bp": center(abs(x) for x in diffs),
        "max_absolute_bp": rounded(max(map(abs, diffs))) if diffs else None,
        "at_least_5bp": sum(abs(x) >= 5 for x in diffs),
    }


def compare_prices(nav, close, prices, strict):
    output = {}
    for sym in obs.NAMES:
        bases = {"issuer_nav": nav[sym]}
        if sym == "SPY":
            bases["pinned_close"] = close
        output[sym] = {
            name: {
                "all": discrepancy(prices[sym], base, prices[sym]),
                "one_calendar_day": discrepancy(prices[sym], base, strict[sym]),
            }
            for name, base in bases.items()
        }
    return output


def volume_scale(quantity, trail):
    """Normalise on the relevant MIDAS denominator, not consolidated or auction volume."""
    days = sorted(quantity.keys() & trail.keys())
    ratios = [D(100) * quantity[d] / trail[d] for d in days]
    return {
        "available": len(days),
        "median_order_pct_of_lagged_shares": center(ratios),
        "maximum_order_pct_of_lagged_shares": rounded(max(ratios)) if ratios else None,
        "over_one_thousandth": sum(quantity[t] * 1000 > trail[t] for t in days),
    }


def quantities(px, keys, balance, target):
    budget = D(balance) * target / 100
    return {t: sizing.quantity(px[t], budget) for t in keys}


def paired_size(px, nav, trail, keys, balance, target):
    stats = {}
    notional = {}
    for sym in obs.NAMES:
        reference = px[sym]
        q = quantities(reference, keys, balance, target)
        original = quantities(nav[sym], keys, balance, target)
        notional[sym] = {t: q[t] * reference[t] for t in keys}
        fees = [costs.commission(q[t], sizing.limit(reference[t])) if q[t] else D(0) for t in keys]
        stats[sym] = {
            "quantity_differs_from_nav": sum(q[t] != original[t] for t in keys),
            "median_shares": center(D(x) for x in q.values()),
            "zero": sum(x == 0 for x in q.values()),
            "between_1_and_99": sum(0 < x < 100 for x in q.values()),
            "median_exposure_pct": center(100 * x / balance for x in notional[sym].values()),
            "median_commission_at_cap_usd": center(fees),
            "relative_order_size": volume_scale(q, trail[sym]),
        }
    budget = D(balance) * target / 100
    require(
        all(0 <= x <= budget for fund in notional.values() for x in fund.values()),
        "order size out of bounds",
    )
    diffs = [abs(budget - notional["SPY"][t]) - abs(budget - notional["SPLG"][t]) for t in keys]
    return {
        "common_dates": len(keys),
        "closer_to_target": {
            "SPLG": sum(x > 0 for x in diffs),
            "SPY": sum(x < 0 for x in diffs),
            "equal": diffs.count(0),
        },
        "funds": stats,
    }


def test_case(days, ends, prices, nav, trail, balance, target):
    shared = sorted(set(days).intersection(*(set(prices[sym]) for sym in obs.NAMES)))
    return {
        "reference_comparison": paired_size(prices, nav, trail, shared, balance, target),
        "month_end_reference_comparison": paired_size(
            prices, nav, trail, sorted(ends.intersection(shared)), balance, target
        ),
        "nav_relative_order_size": {
            sym: {
                label: volume_scale(quantities(nav[sym], seq, balance, target), trail[sym])
                for label, seq in (("all", days), ("month_end", sorted(ends)))
            }
            for sym in obs.NAMES
        },
        "all_reference_dates_quantity_differs_from_nav": {
            sym: sum(
                sizing.quantity(p, D(balance) * target / 100)
                != sizing.quantity(nav[sym][d], D(balance) * target / 100)
                for d, p in prices[sym].items()
            )
            for sym in obs.NAMES
        },
    }


def audit(extra, fetch=False):
    primary, linked, files, archives, quarters = obs.inputs(extra, fetch)
    calendar, days, nav, close = obs.common_period(files)
    ends = {a for a, b in pairwise(days) if a.month != b.month} | {days[-1]}
    require(len(ends) == 15, "expected 15 month ends")
    info, prices, strict = obs.prices(archives, calendar, days)
    activity = obs.activity(quarters, days)
    trails = {name: prior_volume(days, activity[name]) for name in obs.NAMES}
    return {
        "plan_sha256": digest(obs.PLAN),
        "primary_sha256": primary,
        "settlement_hashes": linked,
        "sources": extra,
        "caution": "No fills or return paths. CNS balances are disclosed with delay, prices may differ from closing quotes. MIDAS odd-lot denominators are not measures of opening auction or consolidated liquidity. Ratios describe order scale only.",
        "coverage": info,
        "month_ends": len(ends),
        "comparison_bp": compare_prices(nav, close, prices, strict),
        "activity": {s: activity_stats(activity[s], days) for s in obs.NAMES},
        "independent_budgets": {
            str(balance): {
                str(target): test_case(days, ends, prices, nav, trails, balance, target)
                for target in (50, 100)
            }
            for balance in costs.BALANCES
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Fetch missing registered inputs only")
    saved = json.loads(obs.REPORT.read_bytes())
    require(audit(saved["sources"], parser.parse_args().fetch) == saved, "ETF budget check changed")
    print("Verified same-index calendar, delayed prices, activity and six independent budgets.")


if __name__ == "__main__":
    main()
