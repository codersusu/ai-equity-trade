"""Proposal bookkeeping and illustrative power arithmetic. No price data or strategy execution."""

from __future__ import annotations

import json
from itertools import product
from math import ceil, sqrt
from statistics import NormalDist

from .sources import ROOT, digest, require

DRAFT = ROOT / "spec" / "round2.json"
NORMAL = NormalDist()


def read_draft():
    return json.loads(DRAFT.read_bytes())


def candidate_cells(plan):
    """Yield proposed design cells only, including a flag for confirmatory comparisons."""
    require(plan["status"] == "proposal_only", "not a first-round proposal")
    require(plan["one_sided"] and plan["multiple_testing"] == "Holm", "wrong screening assumptions")
    require(plan["max_gross_exposure"] == 1 and not plan["allow_short"], "long-only, no leverage")
    years = plan["calendar_years"]
    previous_end = None
    for part in ("warmup", "development", "walk_forward", "restricted", "rules_only"):
        a, b = years[part]
        require(a <= b and (previous_end is None or a > previous_end), "overlapping time windows")
        previous_end = b
    fees = plan["cost_scenarios"]
    capital = plan["capital_usd"]
    checks = plan["exposure_checks"]
    require(
        checks["fit_on"] == "development"
        and checks["frozen_through_validation"] is True
        and checks["reestimate_on_evaluation_data"] is False
        and checks["unresolved_input"] == "block"
        and checks["for_primary"] == plan["families"]["A"]["primary"]
        and checks["primary_reference"] == plan["families"]["A"]["control"]
        and checks["secondary_reference"] != checks["primary_reference"]
        and checks["secondary_role"] == "diagnostic_only",
        "exposure control must be fixed without the evaluation sample",
    )
    require(
        plan["primary_cost"] in fees and len(capital) == len(set(capital)) and min(capital) > 0,
        "bad axes",
    )
    for fee in fees.values():
        require(
            fee["other_bp_each_side"] >= 0 and fee["extra_sessions_after_eligible"] >= 0,
            "bad fees or latency",
        )
    variants = set()
    configs = set()
    for family, spec in plan["families"].items():
        require(
            spec["primary"] in spec["variants"]
            and spec["primary_usd"] in capital
            and spec["control"],
            "missing primary or comparator",
        )
        for name, cfg in spec["variants"].items():
            key = (family, json.dumps(cfg, sort_keys=True))
            require(key not in configs and name not in variants, "duplicate signal configuration")
            require(
                cfg["window"] > 0 and cfg["review"] in {"month_end", "week_end", "daily"},
                "invalid frequency or window",
            )
            require(
                cfg["unit"] == "sessions"
                or (cfg["unit"] == "months" and cfg["review"] == "month_end"),
                "ambiguous calendar window",
            )
            if family == "B":
                require(
                    cfg["skip"] >= 1
                    and 0 < cfg["holdings"] <= cfg["retain_rank"] <= cfg["pool_limit"],
                    "invalid rank buffer or skip",
                )
            variants.add(name)
            configs.add(key)
            for usd, cost in product(capital, fees):
                primary = (
                    name == spec["primary"]
                    and usd == spec["primary_usd"]
                    and cost == plan["primary_cost"]
                )
                yield name, usd, cost, primary


def planning_precision(years, sigma, gap, power, alpha, comparisons):
    """Known sigma, IID normal annual log differences, first one-sided Holm cutoff.

    This is sample-size planning, not the inference procedure for market returns.
    """
    require(
        years > 0
        and sigma > 0
        and gap > 0
        and comparisons >= 1
        and 0 < alpha < 0.5
        and 0.5 < power < 1,
        "invalid planning inputs",
    )
    z = NORMAL.inv_cdf(1 - alpha / comparisons)
    k = z + NORMAL.inv_cdf(power)
    return {
        "annual_active_log_sd": sigma,
        "minimum_detectable_annual_log_gap": round(k * sigma / sqrt(years), 6),
        "approx_power_at_example_gap": round(NORMAL.cdf(gap * sqrt(years) / sigma - z), 6),
        "minimum_whole_independent_years_at_example_gap": ceil((k * sigma / gap) ** 2),
    }


def other_years_cagr(target, fixed_returns, years):
    """Compound rate needed over the other years for one target terminal multiple."""
    returns = tuple(fixed_returns)
    require(
        target > -1 and 0 <= len(returns) < years and all(x > -1 for x in returns),
        "nonpositive wealth or no remaining years",
    )
    remaining = (1 + target) ** years
    for fixed in returns:
        remaining /= 1 + fixed
    return remaining ** (1 / (years - len(returns))) - 1


def describe(plan):
    cells = list(candidate_cells(plan))
    start, end = plan["calendar_years"]["walk_forward"]
    n = end - start + 1
    count = sum(primary for *_, primary in cells)
    args = plan["illustration"]
    require(count == len(plan["families"]) and count > 0, "primary test count")
    return {
        "status": plan["status"],
        "proposed_signal_variants": len({k[0] for k in cells}),
        "proposed_variant_capital_cost_cells": len(cells),
        "primary_cells": [list(k[:3]) for k in cells if k[-1]],
        "exposure_checks": plan["exposure_checks"],
        "walk_forward_years": n,
        "known_sd_iid_example_only": [
            planning_precision(
                n,
                sd,
                args["true_annual_mean_log_gap"],
                args["power"],
                plan["familywise_alpha"],
                count,
            )
            for sd in args["annual_active_log_sd"]
        ],
        "ten_year_multiple_if_constant_cagr": {
            str(g): round((1 + g) ** 10, 4) for g in args["challenge_cagrs"]
        },
        "other_eight_years_cagr_if_two_of_ten_years_lose_30pct": {
            str(g): round(other_years_cagr(g, (-0.3, -0.3), 10), 6) for g in args["challenge_cagrs"]
        },
        "gain_needed_to_recover": {str(d): round(d / (1 - d), 4) for d in args["drawdown_depths"]},
    }


if __name__ == "__main__":
    print(json.dumps({"draft_sha256": digest(DRAFT), **describe(read_draft())}, indent=2))
