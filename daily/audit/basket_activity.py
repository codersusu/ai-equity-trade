"""Static share sizing and coverage of delayed reported volume. No orders or investment path."""

import argparse
import json
from collections import Counter, defaultdict
from fractions import Fraction as F
from math import ceil
from statistics import median
from typing import NamedTuple

from . import auction_access, basket_budget, basket_links, costs, panel_inputs
from .basket_links import PLAN, REPORT, TRAIL, N
from .sources import digest, require

MODE = "protect_fixed"


class Case(NamedTuple):
    price: F
    reason: str
    mark_checked: bool
    totals: tuple[int, int, int, int] | None


def distribution(numbers):
    return {"median": median(numbers), "max": max(numbers)} if numbers else None


def activity(cases):
    present = [c.totals for c in cases if c.totals]
    if not present:
        return None
    small_n, n, small_v, v = map(sum, zip(*present, strict=True))
    require(n > 0 and v > 0 and n >= small_n and v >= small_v, "invalid volume aggregates")
    return {
        "rows": len(present),
        "odd_message_pct": F(100 * small_n, n),
        "odd_share_pct": F(100 * small_v, v),
    }


def threshold(subset):
    """Report fractions of volume, not estimates of obtainable liquidity."""
    ratios = [F(TRAIL * q, c.totals[-1]) for q, c in subset if c.totals and q > 0]
    return {
        "positive_with_data": len(ratios),
        "size_over_mean_pct": distribution([100 * r for r in ratios]),
        "over_one_thousandth_at_percent_of_mean": {
            str(p): sum(100000 * r > p for r in ratios) for p in (100, 10, 1)
        },
    }


def budget(cases, capital):
    sizes = [(basket_budget.quantity(c.price, F(capital, N), MODE), c) for c in cases]
    lots = Counter(auction_access.lot(q) for q, c in sizes)
    positive = [q for q, c in sizes if q]
    return {
        "orders_by_size": {k: lots[k] for k in auction_access.CATEGORIES},
        "positive_share_counts": distribution(positive),
        "auction_shares_required_at_point_one_percent": distribution([q * 1000 for q in positive]),
        "activity": threshold(sizes),
        "end_price_checked_activity": threshold([(q, c) for q, c in sizes if c.mark_checked]),
    }


def summary(cases):
    return {
        "all_rows": len(cases),
        "coverage": dict(Counter(c.reason for c in cases)),
        "end_price_agrees_before_volume_screen": sum(c.mark_checked for c in cases),
        "activity": activity(cases),
        "end_price_checked_activity": activity([c for c in cases if c.mark_checked]),
        "budgets": {str(n): budget(cases, n) for n in costs.BALANCES},
    }


def capacity(cases):
    """Cents of starting capital for 100 shares of each of the 30, not a trading minimum."""
    require(len(cases) == N, "expected thirty positions")
    return ceil(100 * N * max(basket_budget.need(100, c.price, MODE) for c in cases))


def overlap(observations):
    """Keep the original pooled result and bound sensitivity to duplicate mark choices."""
    groups = defaultdict(list)
    for symbol, end, mark, totals in observations:
        groups[symbol, end].append((mark, totals))
    differences, quantities = 0, 0
    bounds = {str(x): {"minimum": 0, "maximum": 0} for x in (100, 10, 1)}
    for rows in groups.values():
        require(len({mark.cusip for mark, _ in rows}) == 1, "same symbol and date, different keys")
        require(len({values for _, values in rows}) == 1, "activity totals differ within a date")
        volume = rows[0][1][-1]
        quotes = {mark.price for mark, _ in rows}
        sizes = {basket_budget.quantity(x, F(100000, N), MODE) for x in quotes}
        require(min(sizes) > 0 and volume > 0, "check coverage of the full account")
        differences += len(quotes) > 1
        quantities += len(sizes) > 1
        for p, totals in bounds.items():
            totals["minimum"] += 100000 * TRAIL * min(sizes) > int(p) * volume
            totals["maximum"] += 100000 * TRAIL * max(sizes) > int(p) * volume
    by_symbol = Counter(s for s, _ in groups)
    return {
        "complete_rows": len(observations),
        "distinct_symbol_window_pairs": len(groups),
        "distinct_windows": len({d for _, d in groups}),
        "symbols": len(by_symbol),
        "symbols_with_multiple_end_dates": sum(n > 1 for n in by_symbol.values()),
        "groups_by_multiplicity": dict(Counter(str(len(v)) for v in groups.values())),
        "unequal_marks": differences,
        "unequal_sizes": quantities,
        "over_one_thousandth_at_percent_of_mean": bounds,
    }


def audit(fetch=False):
    plan = json.loads(PLAN.read_bytes())
    require(
        tuple(plan["capital"]) == costs.BALANCES and TRAIL == 20 and N == 30, "changed assumptions"
    )
    source, books, windows, days, calendar, archives, midas = basket_links.inputs(fetch)
    mapped = basket_links.links(books, windows, panel_inputs.relevant(archives, calendar, days))
    symbols = {v.symbol for rows in mapped.values() for v in rows if v.symbol}
    values = basket_links.activity(midas, days, symbols)
    reports = {}
    pooled = []
    complete = []
    missing = Counter()
    for name, book in books.items():
        window = windows[name]
        cases = []
        for mark, link in zip(book, mapped[name], strict=True):
            reason, totals = basket_links.joined(link, window, values)
            cases.append(Case(mark.price, reason, link.end_agrees, totals))
            if totals:
                complete.append((link.symbol, window[-1], mark, totals))
            elif reason == "absent_stock_day":
                missing[str(sum((t, link.symbol) not in values for t in window))] += 1
        reports[name] = {
            "observations": [str(window[0]), str(window[-1])] if window else None,
            "capital_cents_for_100_shares_in_each": capacity(cases),
            **summary(cases),
        }
        pooled.extend(cases)
    require(len(reports) == 11 and len(pooled) == 330, "changed sample")
    return basket_budget.show(
        {
            "plan_sha256": digest(PLAN),
            **source,
            "post_observation": {
                "spec_sha256": digest(PLAN.with_name("basket_overlap.json")),
                "linked_symbols": len(symbols),
                "days_absent": dict(missing),
                **overlap(complete),
            },
            "reports": reports,
            "pooled": summary(pooled),
            "report_level": {
                "capital_cents_for_100_shares_in_each": distribution(
                    [s["capital_cents_for_100_shares_in_each"] for s in reports.values()]
                ),
                "positive_odd_positions": {
                    str(n): distribution(
                        [s["budgets"][str(n)]["orders_by_size"]["odd"] for s in reports.values()]
                    )
                    for n in costs.BALANCES
                },
            },
        }
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fetch", action="store_true", help="retrieve missing fixed inputs")
    args = cli.parse_args()
    require(audit(args.fetch) == json.loads(REPORT.read_bytes()), "basket activity check changed")
    print("Verified 330 retrospective price marks, identity checks and activity calculations.")


if __name__ == "__main__":
    main()
