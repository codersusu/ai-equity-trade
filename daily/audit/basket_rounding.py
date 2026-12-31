"""Static integer allocations for the previously sealed cross sections.

No trade dates, names, price paths, forecasts or performance comparisons.
"""

import argparse
import json
from fractions import Fraction as F
from math import ceil, sqrt

from . import basket_budget as b
from .sources import ROOT, digest, require

PLAN = ROOT / "spec" / "basket_rounding.json"
REPORT = ROOT / "evidence" / "basket_rounding.json"
MODE = "protect_fixed"
MULTIPLES = (F(1), F(3, 2), F(2))
N = 30


def capacity(prices, capital, multiple):
    """Bounds for one whole unit per included name. No weight-tracking claim."""
    unit = sorted(b.need(1, p, MODE) for p in prices)
    ceiling = F(capital, len(prices)) * multiple
    left, possible = F(capital), 0
    for cost in unit:
        if cost > min(ceiling, left):
            break
        possible += 1
        left -= cost
    minimum = max(sum(unit), len(unit) * max(unit) / multiple)
    require((possible == len(unit)) == (minimum <= capital), "inconsistent breadth test")
    return {
        "breadth_bound": possible,
        "minimum_all_cents": ceil(100 * minimum),
        "minimum_without_per_name_limit_cents": ceil(100 * sum(unit)),
    }


def allocation(prices, capital, multiple):
    """Greedy incremental error improvement per reserved dollar, then stable rank.

    Feasibility is guaranteed, global optimality is not. Fees are on the final
    order size, not once for each pass of the rounding calculation.
    """
    require(
        prices
        and all(isinstance(p, F) and p > 0 for p in prices)
        and type(capital) in (int, F)
        and capital > 0
        and isinstance(multiple, F)
        and multiple in MULTIPLES,
        "exact prices, positive budget and registered cap",
    )
    target = F(capital, len(prices))
    ceiling = multiple * target
    q = [b.quantity(p, target, MODE) for p in prices]
    reserved = [b.need(n, p, MODE) for n, p in zip(q, prices, strict=True)]
    left = capital - sum(reserved)
    while True:
        candidates = []
        for i, p in enumerate(prices):
            next_value = b.need(q[i] + 1, p, MODE)
            extra = next_value - reserved[i]
            require(extra > 0, "non-increasing reservation")
            gain = p * (2 * (target - q[i] * p) - p)
            if extra <= left and next_value <= ceiling and gain > 0:
                candidates.append((-gain / extra, i, extra))
        if not candidates:
            break
        _, idx, delta = min(candidates)
        reserved[idx] += delta
        left -= delta
        q[idx] += 1
    require(
        0 <= left == capital - sum(reserved)
        and max(reserved) <= ceiling
        and all(r == b.need(n, p, MODE) for n, p, r in zip(q, prices, reserved, strict=True)),
        "cash or order reservation changed",
    )
    return q


def scenario(prices, capital, multiple):
    q = allocation(prices, capital, multiple)
    mark = [p * n for p, n in zip(prices, q, strict=True)]
    value = sum(mark)
    cost = sum(b.fee(n, p, MODE) for p, n in zip(prices, q, strict=True))
    reserve = sum(b.need(n, p, MODE) for p, n in zip(prices, q, strict=True))
    target = F(capital, len(prices))
    require(0 <= value + cost <= reserve <= capital, "infeasible fees or order size")
    # Keep the entire non-stock balance in the residual bucket before fees.
    distance = sum(max(F(0), target - x) for x in mark) / capital
    require(
        distance == (sum(abs(x - target) for x in mark) + capital - value) / (2 * capital),
        "total variation identity failed",
    )
    bound = capacity(prices, capital, multiple)
    count = sum(bool(n) for n in q)
    require(count <= bound["breadth_bound"], "violates independent capacity constraint")
    return {
        "slots_with_units": count,
        "notional_pct": 100 * value / capital,
        "reserved_pct": 100 * reserve / capital,
        "cost_bp_capital": 10000 * cost / capital,
        "cost_bp_marked_units": 10000 * cost / value if value else None,
        "largest_slot_pct": 100 * max(mark) / capital,
        "above_target": sum(x > target for x in mark),
        "effective_names": value**2 / sum(x * x for x in mark) if value else None,
        "total_variation_pct": 100 * distance,
        "slot_relative_rms_pct": 100 * sqrt(sum((x / target - 1) ** 2 for x in mark) / len(mark)),
        **bound,
    }


def paired(strict, relaxed):
    require(strict.keys() == relaxed.keys() and strict, "incomplete comparison")
    pairs = [(strict[k], relaxed[k]) for k in strict]

    def compare(key):
        diff = [z[key] - a[key] for a, z in pairs if a[key] is not None and z[key] is not None]
        return {
            "n": len(diff),
            "lower": sum(x < 0 for x in diff),
            "unchanged": diff.count(0),
            "higher": sum(x > 0 for x in diff),
        }

    for a, z in pairs:
        require(
            a["total_variation_pct"] >= z["total_variation_pct"]
            and a["slots_with_units"] <= z["slots_with_units"]
            and a["cost_bp_capital"] <= z["cost_bp_capital"],
            "nonmonotone top-up",
        )
    return {
        k: compare(k)
        for k in (
            "total_variation_pct",
            "notional_pct",
            "cost_bp_capital",
            "largest_slot_pct",
            "effective_names",
            "slots_with_units",
        )
    }


def audit(fetch=False):
    old = json.loads(b.REPORT.read_bytes())
    spec = json.loads(PLAN.read_bytes())
    require(
        spec["slots"] == N
        and tuple(map(F, spec["cap_multiples"])) == MULTIPLES
        and tuple(spec["starting_usd"]) == b.costs.BALANCES,
        "changed study scope",
    )
    books, hashes = b.inputs(fetch)
    require(hashes == old["input_sha256"] and old["plan_sha256"] == digest(b.PLAN), "prior changed")
    require(len(books) == 11 and all(len(v) >= N for v in books.values()), "changed cross sections")
    result = {}
    for capital in spec["starting_usd"]:
        prior = old["by_slots"][str(N)]["cases"][str(capital)]
        rows = {
            str(m): {k: scenario(v[:N], capital, m) for k, v in books.items()} for m in MULTIPLES
        }
        for k, r in rows["1"].items():
            baseline = prior[k][MODE]
            cols = {
                "slots_with_units",
                "notional_pct",
                "reserved_pct",
                "effective_names",
                "cost_bp_capital",
                "cost_bp_marked_units",
            }
            require(
                all(b.show(r[col]) == baseline[col] for col in cols),
                "strict sizing differs from previously sealed values",
            )
        result[str(capital)] = {
            "aggregates": {m: b.ranges(list(cases.values())) for m, cases in rows.items()},
            "all_names_possible": {
                m: sum(r["breadth_bound"] == N for r in cases.values()) for m, cases in rows.items()
            },
            "all_names_allocated": {
                m: sum(r["slots_with_units"] == N for r in cases.values())
                for m, cases in rows.items()
            },
            "all_names_possible_aggregate_only": sum(
                r["minimum_without_per_name_limit_cents"] <= 100 * capital
                for r in rows["1"].values()
            ),
            "below_breadth_bound": {
                m: sum(r["slots_with_units"] < r["breadth_bound"] for r in cases.values())
                for m, cases in rows.items()
            },
            "paired_vs_strict": {
                m: paired(rows["1"], cases) for m, cases in rows.items() if m != "1"
            },
        }
    return {
        "spec_sha256": digest(PLAN),
        "baseline_sha256": digest(b.REPORT),
        "cases": len(result) * len(books) * len(MULTIPLES),
        "scope": "11 disclosed cross sections with nominal price marks. No market history, orders, turnover or performance.",
        "by_capital": b.show(result),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="retrieve missing fixed SEC inputs only"
    )
    ref = json.loads(REPORT.read_bytes())
    require(audit(parser.parse_args().fetch) == ref, "integer allocation changed")
    print("Verified 33 strict and 66 pooled whole-share budget illustrations.")


if __name__ == "__main__":
    main()
