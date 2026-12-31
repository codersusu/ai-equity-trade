"""Synthetic fee arithmetic. No historical prices, trading strategy or forecast."""

import json
from decimal import Decimal as D
from decimal import localcontext
from math import prod

from .sources import ROOT, digest, require

PLAN = ROOT / "spec/fixed_fee.json"
REPORT = ROOT / "evidence/fixed_fee.json"
EDGE = D("1.02")


def reference_paths():
    gain = D("1.08")
    bad_first = (D(".60"),) + (gain,) * 8 + (D("1.80"),)
    return {
        "flat": (D(1),) * 10,
        "steady": (gain,) * 10,
        "bad_first": bad_first,
        "bad_last": tuple(reversed(bad_first)),
    }


def check(initial, growth, fees, multiplier):
    require(initial > 0 and multiplier > 0, "positive initial and relative growth required")
    require(len(growth) == len(fees) > 0, "unmatched periods")
    require(all(g > 0 for g in growth) and all(f >= 0 for f in fees), "invalid fee or growth")


def forward(initial, growth, fees, multiplier):
    """Deduct at the start. Report inability to continue without borrowing."""
    check(initial, growth, fees, multiplier)
    balance = D(initial)
    for yr, (g, fee) in enumerate(zip(growth, fees, strict=True), 1):
        if balance <= fee:
            return yr, balance  # intact funds immediately before the unpayable renewal
        balance = (balance - fee) * g * multiplier
    return None, balance


def discounted_gap(initial, growth, fees, multiplier):
    """Terminal difference to reference, discounted at the pre-fee scaled factors.

    At parity all prefix balances stay positive with nonnegative spending and
    positive factors. Discounted spending stops one period before the endpoint.
    """
    check(initial, growth, fees, multiplier)
    factor, present = D(1), D(0)
    for g, fee in zip(growth, fees, strict=True):
        present += fee / factor
        factor *= g * multiplier
    return initial * (1 - 1 / multiplier ** len(growth)) - present


def hurdle(initial, growth, fees):
    check(initial, growth, fees, D(1))
    require(initial > fees[0], "no investable principal at inception")
    if not any(fees):
        return D(1)
    lo, hi = D(1), D(2)
    while discounted_gap(initial, growth, fees, hi) < 0:
        hi *= 2
    # A positive horizon and nonnegative fees make the discounted gap strictly increasing.
    for _ in range(110):
        mid = (lo + hi) / 2
        if discounted_gap(initial, growth, fees, mid) < 0:
            lo = mid
        else:
            hi = mid
    return hi


def maximum_fee(initial, growth, multiplier):
    """Constant advance expense at parity, by discounted unit payments."""
    require(multiplier > 1, "positive advantage required for fee budget")
    check(initial, growth, [0] * len(growth), multiplier)
    factor, price = D(1), D(0)
    for g in growth:
        price += 1 / factor
        factor *= g * multiplier
    return initial * (1 - 1 / multiplier ** len(growth)) / price


def fmt(value):
    return format(value, ".8f")


def report(initial, growth):
    rows = {}
    base = prod(growth)
    compound = base ** (D(1) / len(growth))
    target = initial * base
    ceiling = maximum_fee(initial, growth, EDGE)

    def verify(fees, scale):
        missed, balance = forward(initial, growth, fees, scale)
        require(missed is None and abs(balance - target) < D("1e-18"), "failed forward check")

    verify((ceiling,) * len(growth), EDGE)
    for fee, once in [(0, False), (99, False), (299, False), (499, False), (299, True)]:
        fees = (D(fee),) + (D(0) if once else D(fee),) * (len(growth) - 1)
        m = hurdle(initial, growth, fees)
        verify(fees, m)
        blocked, balance = forward(initial, growth, fees, D(1))
        rows[("once" if once else "annual") + str(fee)] = {
            "required_relative_growth_pct": fmt(100 * (m - 1)),
            "required_pre_fee_cagr_difference_pp": fmt(100 * (m - 1) * compound),
            "no_edge_blocked_year": blocked,
            "no_edge_terminal_usd": fmt(balance) if not blocked else None,
            "no_edge_balance_before_block_usd": fmt(balance) if blocked else None,
        }
    return {
        "reference_cagr_pct": fmt(100 * (compound - 1)),
        "reference_terminal_usd": fmt(target),
        "relative_2pct_max_annual_usd": fmt(ceiling),
        "relative_2pct_min_start_for_299_usd": fmt(D(299) * initial / ceiling),
        "scenarios": rows,
    }


def audit():
    with localcontext() as ctx:
        ctx.prec = 48
        return {
            "spec_sha256": digest(PLAN),
            "annual_gross_factors": {k: list(map(str, x)) for k, x in reference_paths().items()},
            "synthetic": {
                k: {str(c): report(c, v) for c in (1000, 10000, 100000)}
                for k, v in reference_paths().items()
            },
        }


def main():
    require(audit() == json.loads(REPORT.read_bytes()), "changed break-even arithmetic")
    print("Verified 60 synthetic fee hurdles and 12 fee ceilings. No market data.")


if __name__ == "__main__":
    main()
