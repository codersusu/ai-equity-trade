"""A cross-sectional diagnostic only. No ETF returns, trading signals or selection."""

from __future__ import annotations

import argparse
import json
from fractions import Fraction as F
from itertools import combinations

from . import basket_budget as bb
from . import sector_inputs as inputs
from . import sector_links as links
from . import valuation as v
from .costs import BALANCES
from .sources import digest, require

MODE = "protect_fixed"


def weights(book):
    values = {row.isin: F(row.value) for row in book}
    require(
        book and len(values) == len(book) and None not in values and min(values.values()) > 0,
        "non-unique or unvalued positions",
    )
    total = sum(values.values())
    return {k: x / total for k, x in values.items()}


def flatten(sleeves, allocation):
    require(
        allocation and min(allocation.values()) > 0 and sum(allocation.values()) == 1,
        "invalid full allocation",
    )
    flat = {}
    for symbol, a in allocation.items():
        w = sleeves[symbol]
        require(
            w and min(w.values()) > 0 and sum(w.values()) == 1 and not flat.keys() & w.keys(),
            "disjoint full positive sleeves required",
        )
        flat.update({k: v * a for k, v in w.items()})
    return flat


def uniform(keys):
    require(keys and len(set(keys)) == len(keys), "empty or duplicated portfolio")
    return {s: F(1, len(keys)) for s in keys}


def describe(w, spy):
    require(
        sum(w.values()) == sum(spy.values()) == 1 and min(w.values()) > 0 and min(spy.values()) > 0,
        "expected fully invested common-stock weights",
    )
    top = sorted(w.values(), reverse=True)
    dist = sum(abs(spy.get(k, 0) - w.get(k, 0)) for k in set(w) | set(spy)) / 2
    return {
        "classes": len(w),
        "effective_classes": F(1) / sum(x * x for x in top),
        "largest_pct": 100 * top[0],
        "top_five_pct": 100 * sum(top[:5]),
        "active_share_vs_spy_pct": 100 * dist,
    }


def concentration(sleeves, spy, triples):
    whole = flatten(sleeves, uniform(tuple(sleeves)))
    require(whole.keys() == spy.keys(), "portfolio comparison needs complete partition")
    relative = {t: sum(spy[k] for k in values) for t, values in sleeves.items()}
    at_spy = flatten(sleeves, relative)
    rows = [describe(flatten(sleeves, uniform(keys)), spy) for keys in triples]
    return bb.show(
        {
            "spy": describe(spy, spy),
            "equal_sectors": describe(whole, spy),
            "sectors_at_spy_weights_diagnostic": describe(at_spy, spy),
            "equal_triples": bb.ranges(rows),
            "above_5pct": sum(v["largest_pct"] > 5 for v in rows),
            "above_10pct": sum(v["largest_pct"] > 10 for v in rows),
            "triple_count": len(rows),
        }
    )


def budget(keys, prices, maxima, capital):
    selected = [prices[k] for k in keys]
    cap = F(capital, len(keys))
    units = [bb.quantity(p, cap, MODE) for p in selected]
    values = [n * p for n, p in zip(units, selected, strict=True)]
    fees = sum(bb.fee(n, p, MODE) for n, p in zip(units, selected, strict=True))
    reserved = sum(bb.need(n, p, MODE) for n, p in zip(units, selected, strict=True))
    require(0 <= sum(values) + fees <= reserved <= capital, "infeasible notional budget")
    # Disjoint stock sleeves have already been checked. Normalize *within*
    # each sleeve; the outer measurement always uses starting capital.
    largest = max(x * maxima[k] for k, x in zip(keys, values, strict=True))
    return {
        "minimum_capital_cents": bb.minimum(selected, MODE),
        "slots": sum(n > 0 for n in units),
        "notional_pct": 100 * sum(values) / capital,
        "cost_bp_capital": 10000 * fees / capital,
        "largest_class_of_capital_pct": 100 * largest / capital,
    }


def implementation(books, spy, triples, marks):
    symbols = sorted(books)
    maxima = {k: max(w.values()) for k, w in (books | {"SPY": spy}).items()}
    budgets = {}
    eligible = [t for t in triples if set(t) <= marks.keys()]
    complete = set(symbols) <= marks.keys()
    for capital in BALANCES:
        rows = [budget(t, marks, maxima, capital) for t in eligible]
        budgets[str(capital)] = bb.show(
            {
                "spy": budget(["SPY"], marks, maxima, capital) if "SPY" in marks else None,
                "equal_sectors": budget(symbols, marks, maxima, capital) if complete else None,
                "triples_with_marks": len(rows),
                "triples_fitting_three": sum(x["slots"] == 3 for x in rows),
                "equal_triples": bb.ranges(rows) if rows else None,
            }
        )
    return budgets


def analyze(hashes, bulk_hash, stats, hist, net, own, lines, spy, spy_nav, lag, mapping, mgrs):
    require(set(own) == set(net) and len(own) == 11 and "SPY" not in own, "incomplete family")
    plan = json.loads(inputs.PLAN.read_bytes())
    require(plan["as_of"] == str(v.PERIOD) and plan["cik"] == inputs.FAMILY, "different snapshot")
    checks = {k: links.reconcile(book, net[k]) for k, book in own.items()}
    checks["SPY"] = links.reconcile(spy, spy_nav)
    primary = links.match(own, spy, False)
    secondary = links.match(own, spy, True)
    diag, marks = links.fund_marks(set(own) | {"SPY"}, lines, mapping, mgrs)
    report = {
        "scope": "2019-12-31 long equity sleeves. Equal split diagnostics only, no rankings, P&L, fills or historical sector database. Actual percentages of fund NAV given separately.",
        "plan_sha256": digest(inputs.PLAN),
        "linkage_sha256": digest(inputs.IDENTIFIERS),
        "primary_sha256": hashes,
        "quarter_sha256": bulk_hash,
        "extraction": stats,
        "spy_lag_days": lag,
        "percentage_checks": checks,
        "local_key": primary,
        "isin": secondary,
        "manager_links": hist,
        "marks": diag,
        "first_missing": sorted(set(own) - marks["ticker"].keys()),
        "second_missing": sorted(set(own) - marks["filing"].keys()),
    }
    if (
        not secondary["complete_partition"]
        or secondary["pair_different_marks"]
        or any(t["above_005_pp"] for t in checks.values())
    ):
        report["status"] = "stop_for_identity_or_valuation"
        return report
    sleeves = {k: weights(b) for k, b in own.items()}
    market = weights(spy)
    triples = list(combinations(sorted(own), 3))
    require(len(triples) == 165, "wrong partition size")
    return report | {
        "status": "matched_using_followup",
        "concentration": concentration(sleeves, market, triples),
        "static_budgets": {
            route: implementation(sleeves, market, triples, px) for route, px in marks.items()
        },
    }


def audit(fetch=False):
    paths, hashes, bulk = inputs.inputs(fetch)
    directory = inputs.registry(paths[inputs.DIRECTORY])
    spy, nav, lag = inputs.spy(paths)
    keys, counts, managers = inputs.institutional(paths, set(directory.values()) | {"SPY"})
    stats, net, books, lines = inputs.sectors(bulk, directory, keys)
    return analyze(
        hashes, digest(bulk), stats, counts, net, books, lines, spy, nav, lag, keys, managers
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="Fetch only missing frozen SEC sources"
    )
    reference = json.loads(inputs.RESULTS.read_bytes())
    require(audit(parser.parse_args().fetch) == reference, "sector snapshot differs")
    print("Verified sector coverage, stock concentration and whole-unit constraints.")


if __name__ == "__main__":
    main()
