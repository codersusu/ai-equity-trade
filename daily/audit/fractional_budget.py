"""Separate order precision, missing stock eligibility and fees on existing SEC marks."""

import argparse
import json
from fractions import Fraction as F
from itertools import accumulate

from . import basket_budget as b
from .sources import ROOT, digest, require

PLAN = ROOT / "spec/fractional_budget.json"
REPORT = ROOT / "evidence/fractional_budget.json"
N = 30
SCALES = {"whole": [0, 0], "thousandth": [3, 0], "billionth": [9, 0], "cost_stress": [3, 100]}


def slot(p, budget, decimals, charge):
    """Exact unit count and the three amounts in dollars, no auction or fill assumption."""
    require(
        isinstance(p, F) and isinstance(budget, F) and budget > 0, "use exact prices and budgets"
    )
    require(isinstance(decimals, int) and 0 <= decimals <= 9, "bad quantity grid")
    require(isinstance(charge, int) and charge >= 0, "bad proportional charge")
    limit = b.limit(p)
    unit = 10**decimals
    rate = b.BP5 + F(charge, 10000)
    step = limit * (1 + rate) / unit
    units = budget // step
    require(units * step <= budget < (units + 1) * step, "unexpected size")
    if decimals and min(p, limit) * units < unit:
        units = 0
    value = p * units / unit
    reserve = step * units
    require(0 <= value * (1 + rate) <= reserve <= budget, "slot budget")
    return units, value, reserve, rate * value


def amounts(prices, capital, decimals, charge):
    require(len(prices) == N and capital in b.costs.BALANCES, "wrong case")
    slots = [slot(p, F(capital, N), decimals, charge) for p in prices]
    units, values, reserved, costs = zip(*slots, strict=True)
    total = sum(values)
    cost = sum(costs)
    return (
        {
            "slots_with_units": sum(q > 0 for q in units),
            "notional_pct": 100 * total / capital,
            "reserved_pct": 100 * sum(reserved) / capital,
            "cost_bp_capital": 10000 * cost / capital,
            "cost_bp_marked_units": 10000 * cost / total if total else None,
            "effective_names": total**2 / sum(v**2 for v in values) if total else None,
        },
        units,
        values,
    )


def bounds(fallback, available, capital):
    """Extrema for each subset size. Positions and budgets are separable even at ties."""
    require(len(fallback) == len(available) > 0 and capital > 0, "unpaired sizes or bad capital")
    require(all(x >= 0 for seq in (fallback, available) for x in seq), "negative stock amount")
    changes = sorted(y - x for x, y in zip(fallback, available, strict=True))
    start = sum(fallback, F(0))
    require(max(start, sum(available)) <= capital, "overspent")
    lower = [100 * x / capital for x in accumulate(changes, initial=start)]
    upper = [100 * x / capital for x in accumulate(reversed(changes), initial=start)]
    require(all(0 <= a <= b <= 100 for a, b in zip(lower, upper, strict=True)), "bound violation")
    return lower, upper


def coverage(fallback, available, capital):
    lower, upper = bounds(fallback, available, capital)
    require(len(lower) == N + 1, "wrong universe")
    # If the $1 minimum ever blocks a whole share, a larger eligible set may not help.
    require(
        all(y >= x for x, y in zip(fallback, available, strict=True)), "non-monotone eligibility"
    )
    stats = {"lowest_at_27_pct": lower[27], "highest_at_27_pct": upper[27]}
    for target in (90, 95):
        for kind, sequence in (("possible", upper), ("guaranteed", lower)):
            stats[f"{kind}_{target}"] = next(
                (i for i, x in enumerate(sequence) if x >= target), None
            )
    return stats, [[b.show(a), b.show(z)] for a, z in zip(lower, upper, strict=True)]


def scenario(prices, capital, saved):
    metrics = {}
    counts = {}
    dollars = {}
    for mode, (decimals, charge) in SCALES.items():
        metrics[mode], counts[mode], dollars[mode] = amounts(prices, capital, decimals, charge)
    require(all(b.show(v) == saved[k] for k, v in metrics["whole"].items()), "control mismatch")
    for a, z in zip(dollars["thousandth"], dollars["billionth"], strict=True):
        require(z >= a, "finer grid shrank")
    require(
        all(a >= z for a, z in zip(counts["thousandth"], counts["cost_stress"], strict=True)),
        "fee increased order quantity",
    )
    curves = {}
    for label, floor in (("whole_fallback", dollars["whole"]), ("unfilled", (F(0),) * N)):
        metrics[label], curves[label] = coverage(floor, dollars["thousandth"], capital)
    return metrics, curves, counts


def audit(fetch=False):
    plan = json.loads(PLAN.read_bytes())
    require(
        plan["slots"] == N
        and tuple(plan["starting_usd"]) == b.costs.BALANCES
        and plan["conditions"] == SCALES,
        "wrong grid",
    )
    marks, hashes = b.inputs(fetch)
    old = json.loads(b.REPORT.read_bytes())
    require(
        old["input_sha256"] == hashes and old["plan_sha256"] == digest(b.PLAN), "wrong controls"
    )
    trials = {}
    for capital in b.costs.BALANCES:
        cases = {}
        controls = old["by_slots"][str(N)]["cases"][str(capital)]
        for key, p in marks.items():
            measures, curves, counts = scenario(
                p[:N], capital, controls[key]["protect_zero_commission"]
            )
            cases[key] = {
                "measures": measures,
                "bounds_by_count_0_to_30_pct": curves,
                "quantity_in_grid_units_by_rank": {k: list(v) for k, v in counts.items()},
            }
        summary = {k: b.ranges([r["measures"][k] for r in cases.values()]) for k in measures}
        trials[str(capital)] = {
            "summary": b.show(summary),
            "cases": {k: {**r, "measures": b.show(r["measures"])} for k, r in cases.items()},
        }
    return {
        "plan_sha256": digest(PLAN),
        "control_sha256": digest(b.REPORT),
        "input_sha256": hashes,
        "scope": "Nominal EC/Long marks only. Precision is hypothetical. No evidence of eligibility, routing, auction fills, execution or investment outcomes.",
        "cases_including_controls": len(marks) * len(trials) * len(SCALES),
        "by_capital": trials,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="Fetch missing reports and indices only"
    )
    saved = json.loads(REPORT.read_bytes())
    require(audit(parser.parse_args().fetch) == saved, "changed size, cost or eligibility bound")
    print("Verified 33 whole and 99 fractional budgets, including exact eligibility bounds.")


if __name__ == "__main__":
    main()
