"""Static share-unit budgets on previously disclosed ETF marks, never an account path."""

import argparse
import json
from decimal import Decimal as D
from fractions import Fraction as F
from math import ceil
from statistics import median

from . import costs, momentum_holdings
from .reading_inputs import checked
from .sources import MB, MOMENTUM_REPORTS, REFERENCE, ROOT, URLS, digest, require

PLAN = ROOT / "spec/basket_budget.json"
REPORT = ROOT / "evidence/basket_budget.json"
MODES = ("unit_only", "protect_zero_commission", "protect_fixed")
SIZES = (30, 50)
BP5 = F(5, 10000)


def limit(p):
    require(isinstance(p, F) and p > 0, "positive exact reference value required")
    x = F((p * 102) // 1, 100)
    require(x >= p, "inspect sub-dollar rounding")
    return x


def fee(q, p, mode):
    require(
        mode in MODES and isinstance(q, int) and q >= 0 and isinstance(p, F) and p > 0,
        "invalid slot",
    )
    if mode == "unit_only" or not q:
        return F(0)
    stress = q * p * BP5
    if mode == "protect_zero_commission":
        return stress
    return stress + min(q * p / 100, max(F(1), F(q, 200)))


def need(q, p, mode):
    x = p if mode == "unit_only" else limit(p)
    return q * x + fee(q, x, mode)


def quantity(p, cap, mode):
    """Integer optimum per slot. Do not look ahead to any execution price."""
    require(isinstance(cap, F) and cap > 0, "invalid cash cap")
    a, b = 0, cap // p + 1
    while b - a > 1:
        q = (a + b) // 2
        if need(q, p, mode) <= cap:
            a = q
        else:
            b = q
    require(need(a, p, mode) <= cap < need(a + 1, p, mode), "not the affordable quantity")
    return a


def minimum(prices, mode):
    """Cents of starting cash needed to have a place for one whole unit per slot."""
    require(bool(prices), "no prices")
    return ceil(100 * len(prices) * max(need(1, p, mode) for p in prices))


def account(prices, capital, k, mode, baseline=None):
    """Already sorted by filed position amount. Residual and costs are marks only."""
    require(0 < k <= len(prices) and capital > 0, "invalid scenario")
    cap = F(capital, k)
    counts = [quantity(p, cap, mode) for p in prices]
    amounts = [n * p for n, p in zip(counts, prices, strict=True)]
    book = sum(amounts[:k], F())
    charge = sum(fee(n, p, mode) for n, p in zip(counts[:k], prices[:k], strict=True))
    reserved = sum(need(n, p, mode) for n, p in zip(counts[:k], prices[:k], strict=True))
    require(0 <= book + charge <= reserved <= capital, "budget violation")
    if baseline is not None:
        require(
            all(u <= v for u, v in zip(counts, baseline, strict=True)),
            "relaxed constraint reduced units",
        )
    else:
        require(mode == "unit_only", "need prior units for controls")
    return {
        "slots_with_units": sum(bool(v) for v in counts[:k]),
        "fewer_units_than_preceding_mode": sum(
            u < v for u, v in zip(counts[:k], (baseline or counts)[:k], strict=True)
        ),
        "notional_pct": 100 * book / capital,
        "reserved_pct": 100 * reserved / capital,
        "remaining_after_marked_cost_pct": 100 * (capital - book - charge) / capital,
        "cost_bp_capital": 10000 * charge / capital,
        "cost_bp_marked_units": 10000 * charge / book if book else None,
        "effective_names": book**2 / sum(v**2 for v in amounts[:k]) if book else None,
        "uniform_expected_slots": F(k * sum(bool(c) for c in counts), len(counts)),
        "uniform_expected_notional_pct": 100 * k * sum(amounts, F()) / (len(amounts) * capital),
    }, counts


def priced(equity):
    order = sorted(equity, key=lambda key: (-equity[key][1], key))
    return [F(equity[key][1]) / equity[key][0] for key in order]


def show(x):
    if isinstance(x, dict):
        return {k: show(v) for k, v in x.items()}
    if isinstance(x, (F, float)):
        # Convert only once after exact comparisons, never on a quantity decision.
        f = F(x)
        return str((D(f.numerator) / D(f.denominator)).quantize(D("0.000001")))
    return x


def ranges(rows):
    require(
        bool(rows) and all(r.keys() == rows[0].keys() for r in rows), "incomplete comparable cases"
    )
    out = {}
    for key in rows[0]:
        seq = [F(r[key]) for r in rows if r[key] is not None]
        out[key] = (
            {"n": len(seq), "min": min(seq), "median": median(seq), "max": max(seq)}
            if seq
            else {"n": 0}
        )
    return out


def evaluate(books, k):
    small = {key: len(p) for key, p in books.items() if len(p) < k}
    use = {key: p for key, p in books.items() if key not in small}
    threshold = {key: {mode: minimum(p[:k], mode) for mode in MODES} for key, p in use.items()}
    cases = {}
    summaries = {}
    for capital in costs.BALANCES:
        histories = {}
        aggregates = {}
        for key, p in use.items():
            prior = None
            per_mode = {}
            for mode in MODES:
                per_mode[mode], prior = account(p, capital, k, mode, prior)
            histories[key] = per_mode
        for mode in MODES:
            aggregates[mode] = ranges([r[mode] for r in histories.values()])
        cases[str(capital)] = histories
        summaries[str(capital)] = aggregates
    return {
        "fewer_rows_than_slots": small,
        "valid_reports": len(use),
        "minimum_capital_cents": threshold,
        "summary_minimum_cents": ranges(list(threshold.values())),
        "cases": cases,
        "summary": summaries,
    }


def paired(by_slots):
    """Extra view after inspecting the aggregates. No new cases or pricing rules."""
    left = by_slots["30"]["cases"]
    right = by_slots["50"]["cases"]
    results = {}
    for capital in left:
        keys = sorted(right[capital])
        require(keys and set(keys).issubset(left[capital]), "unknown report")
        a = [left[capital][k]["protect_fixed"]["notional_pct"] for k in keys]
        b = [right[capital][k]["protect_fixed"]["notional_pct"] for k in keys]
        results[capital] = {
            "matched": len(keys),
            "median_30_pct": median(a),
            "median_50_pct": median(b),
            "lower_at_50": sum(x > y for x, y in zip(a, b, strict=True)),
        }
    return results


def inputs(allow_fetch):
    main = json.loads(REFERENCE.read_bytes())
    frozen = main["checks"]["momentum_fund_holdings"]["filings"]
    marks = {}
    hashes = {}
    paths = {}
    for key, acc in MOMENTUM_REPORTS.items():
        if key.endswith("A"):
            continue
        for suffix in ("", "_index"):
            name = "momentum_" + key + suffix
            meta = main["sources"][name]
            require(meta["url"] == URLS[name], "changed holding file")
            hashes[name] = meta["sha256"]
            paths[name] = checked(meta, 20 * MB, allow_fetch)
        summary, (positions, *_) = momentum_holdings.read(paths, key, acc)
        require(frozen[key] == summary, "different N-PORT snapshot")
        marks[key] = priced(positions)
    require(len(marks) == 11 and sum(map(len, marks.values())) == 984, "changed scope")
    return marks, hashes


def audit(fetch=False):
    plan = json.loads(PLAN.read_bytes())
    require(
        tuple(plan["slots"]) == SIZES and tuple(plan["starting_usd"]) == costs.BALANCES,
        "different budgets",
    )
    marks, hashes = inputs(fetch)
    groups = {str(k): evaluate(marks, k) for k in SIZES}
    return {
        "plan_sha256": digest(PLAN),
        "input_sha256": hashes,
        "scope": "Nominal EC/Long unit values in 11 retrospective disclosures. Per-slot arithmetic only. Not a portfolio selection, historical opportunity, broker fill, or investment outcome.",
        "cases_evaluated": sum(len(p) >= k for p in marks.values() for k in SIZES)
        * len(costs.BALANCES)
        * len(MODES),
        "by_slots": show(groups),
        "post_result_matched_reports": show(paired(groups)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Fetch only missing reports and indices from the main manifest",
    )
    saved = json.loads(REPORT.read_bytes())
    require(saved["plan_sha256"] == digest(PLAN), "changed static budget design")
    require(audit(parser.parse_args().fetch) == saved, "changed unit scenario")
    print(
        f"Verified 11 retrospective disclosures and {saved['cases_evaluated']} static budget cases."
    )


if __name__ == "__main__":
    main()
