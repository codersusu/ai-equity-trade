"""Exposure, timing and compounding. Deterministic identities; no quotes or signal model.

Use common intervals on which both gross references are buy-and-hold between
resets. A change of measurement grid changes the components, not their sum.
The fixtures neither implement the proposed rules nor measure any returns on data.
"""

from __future__ import annotations

import json
from fractions import Fraction
from math import fsum, isfinite, log, log1p, sqrt
from statistics import mean

from .sources import require


def gap(weight, risky, cash):
    """Log of a weighted arithmetic mean less weighted mean of logs."""
    require(isfinite(weight) and 0 <= weight <= 1, "long-only unit budget")
    require(all(isfinite(v) and v > 0 for v in (risky, cash)), "gross factors must be positive")
    return log((1 - weight) * cash + weight * risky) - fsum(
        [weight * log(risky), (1 - weight) * log(cash)]
    )


def decompose(intervals, fixed):
    """Inputs: (stock gross, cash gross, initial stock fraction) for each period.

    'fixed' is a scalar weight set ex ante. The sample average is used solely
    for ex post attribution, never as the weight of the investable control.
    """
    return paired((g, c, w, fixed) for g, c, w in intervals)


def paired(intervals):
    """Gross factors and actual beginning weights (g, c, strategy, control).

    With a finer grid the control can drift. Its own alignment with returns
    matters even when no active choice changed the target.
    """
    rows = list(intervals)
    require(rows, "empty measurement window")
    blend = fsum(gap(w, g, c) - gap(b, g, c) for g, c, w, b in rows)
    s = mean(w for _, _, w, _ in rows)
    base = mean(b for _, _, _, b in rows)
    relative = [log(g) - log(c) for g, c, _, _ in rows]
    exposure = (s - base) * fsum(relative)
    mean_x = mean(relative)
    timing = fsum(((w - s) - (b - base)) * (x - mean_x) for (_, _, w, b), x in zip(rows, relative))
    direct = fsum(log((1 - w) * c + w * g) - log((1 - b) * c + b * g) for g, c, w, b in rows)
    require(
        abs(fsum([exposure, timing, blend, -direct])) <= 1e-12 * max(1, len(rows)),
        "identity failure",
    )
    return {
        "average_weight": s,
        "average_control_weight": base,
        "exposure_log": exposure,
        "timing_log": timing,
        "mix_difference_log": blend,
        "total_relative_log": direct,
    }


def independent_switch(p=0.5, sigma=0.18):
    """Equal probability +/- move, independent 0/1 exposure, zero interest.

    sigma is annualized standard deviation of monthly simple stock returns.
    The calculation uses an exact two-point distribution, not a Monte Carlo.
    """
    require(0 < p < 1 and 0 < sigma < sqrt(12), "interior participation and positive gross factors")
    move = sigma / sqrt(12)

    def fixed_log(w):
        return 6 * log1p(-((w * move) ** 2))

    switched = p * fixed_log(1)
    hurdle = fixed_log(p) - switched
    return {
        "hypothetical_stock_annual_sd": sigma,
        "mean_stock_weight": p,
        "switch_annual_sd": sqrt(p) * sigma,
        "fixed_annual_sd": p * sigma,
        "same_sd_weight_under_null": sqrt(p),
        "log_bp_switch_minus_equal_exposure_per_year": -10000 * hurdle,
        "log_bp_switch_minus_equal_vol_per_year": 10000 * (switched - fixed_log(sqrt(p))),
        "log_bp_per_month_conditional_spread_to_offset_gap_if_marginals_fixed": (
            10000 * hurdle / (12 * p * (1 - p))
        ),
    }


def ex_date(previous, split, receivable, boundary, close):
    """Split an incumbent's total return at one hypothetical valuation point.

    The holder starts with one old share. Units are integers or Fractions.
    Split is new shares per old share, the fixed receivable per old share is
    still unpaid, and prices after the split are per new share. No fees, tax,
    other cash flows, withholding, odd-lot liquidation or time discounting.
    The boundary price is a mark, never a promised fill.
    """
    require(
        all(type(x) in (int, Fraction) and x > 0 for x in (previous, split, boundary, close))
        and type(receivable) in (int, Fraction)
        and receivable >= 0,
        "exact positive inputs and a nonnegative receivable",
    )
    initial = Fraction(previous)
    mark = Fraction(split) * boundary + receivable
    end = Fraction(split) * close + receivable
    new_buyer = Fraction(close) / boundary
    whole = end / initial
    return {
        "whole": whole,
        "incumbent_first": mark / initial,
        "incumbent_second": end / mark,
        "new_buyer_second": new_buyer,
        "residual_first_given_stock_only_second": whole / new_buyer,
        "error_bp_if_receivable_moves_like_shares": 10_000 * (mark / initial * new_buyer - whole),
    }


def examples():
    # Hard-coded weights and arithmetic inputs. No search over mixed schedules.
    four = decompose([(1.1, 1, 1), (0.9, 1, 1), (1.1, 1, 0), (0.9, 1, 0)], 0.5)
    return {
        "illustrative_only": True,
        "uses_market_data": False,
        "four_equal_periods": four,
        "two_point_distribution": independent_switch(),
        "ex_date_gross_factors_except_bp": {
            k: {name: float(value) for name, value in ex_date(100, 2, 2, price, 51).items()}
            for k, price in (("auction_mark", 49), ("first_half_hour_vwap", 50))
        },
    }


if __name__ == "__main__":
    print(json.dumps(examples(), indent=2))
