"""Static USD tier arithmetic for measuring non-signal sources of active income.

One qualifying securities account, no borrow, sweep program, FX, other segments
or collateral.  Daily balances below are independent snapshots. They are never
a path, a customer statement, a forecast, or the default cash model. See DATA.md
for the two source versions and the inconsistent simple example on the rate page.
"""

from __future__ import annotations

import json
from fractions import Fraction as F

from .sources import require

THRESHOLD = 10_000
FULL_NAV = 100_000
DEMO_RATE = F(364, 10_000)
BASIS = 360


def exact(amount):
    return type(amount) in (int, F)


def annual_usd(nav, settled, rate):
    """The unrounded, simple annual quote in dollars, holding today's inputs fixed."""
    require(
        all(exact(x) for x in (nav, settled, rate))
        and nav > 0
        and 0 <= settled <= nav
        and rate >= 0,
        "ordinary unleveraged USD snapshot with an exact nonnegative credit rate required",
    )
    return min(1, F(nav, FULL_NAV)) * rate * max(0, settled - THRESHOLD)


def cents_per_day(nav, settled, rate):
    """Nearest cent. The published illustration doesn't resolve exact half cents."""
    gross = F(annual_usd(nav, settled, rate) * 100, BASIS)
    lower = int(gross)
    require(gross - lower != F(1, 2), "tie at half a cent needs account evidence")
    return lower + int(gross - lower > F(1, 2))


def unrounded_gap(nav, cash_fraction, rate):
    """All-or-nothing vs. steady cash at equal exposure. Same NAV and quoted rate."""
    require(exact(cash_fraction) and 0 <= cash_fraction <= 1, "invalid fraction")
    direct = cash_fraction * annual_usd(nav, nav, rate) - annual_usd(nav, cash_fraction * nav, rate)
    if nav <= THRESHOLD:
        check = 0
    else:
        check = min(cash_fraction * (nav - THRESHOLD), (1 - cash_fraction) * THRESHOLD)
    require(direct == rate * min(1, F(nav, FULL_NAV)) * check, "tier decomposition failed")
    return direct


def comparison(nav, rate):
    """Sum 360 separate day counts with fixed NAV. No capitalization or rebalancing."""
    high = annual_usd(nav, nav, rate)
    low = annual_usd(nav, 0, rate)
    fixed = annual_usd(nav, F(nav, 2), rate)
    mixed = F(high + low, 2)
    require(mixed - fixed == unrounded_gap(nav, F(1, 2), rate), "wrong midpoint")
    assert BASIS % 2 == 0
    mixed_cents = (BASIS // 2) * (cents_per_day(nav, nav, rate) + cents_per_day(nav, 0, rate))
    fixed_cents = BASIS * cents_per_day(nav, F(nav, 2), rate)
    return {
        "nav_usd": nav,
        "unrounded_all_cash_usd": float(high),
        "unrounded_half_time_all_cash_usd": float(mixed),
        "unrounded_always_half_cash_usd": float(fixed),
        "unrounded_gap_bp_nav": float(10_000 * (mixed - fixed) / nav),
        "rounded_half_time_all_cash_cents": mixed_cents,
        "rounded_always_half_cash_cents": fixed_cents,
        "rounded_gap_bp_nav": float(F(100 * (mixed_cents - fixed_cents), nav)),
    }


def allocation(accounts, rate):
    """Exactly the same assets in aggregate. Report daily interest in cents."""
    require(
        accounts
        and sum(n for n, x in accounts) == 100_000
        and sum(x for n, x in accounts) == 50_000,
        "mismatched combined assets or cash",
    )
    return sum(cents_per_day(n, x, rate) for n, x in accounts)


def examples():
    # The published comparison table quotes annual blended rates on CASH.
    controls = ((20_000, 5_000), (80_000, 20_000), (320_000, 80_000))
    rates = [annual_usd(n, x, DEMO_RATE) * 100 / x for n, x in controls]
    require(rates == [0, F(1456, 1000), F(3185, 1000)], "comparison rates differ")
    return {
        "scope": "Non-compounded illustration only. No trades, fees, or historical rate path.",
        "regular_usd_basis": BASIS,
        "hypothetical_above_threshold_bp": int(DEMO_RATE * 10_000),
        "published_case_blended_pct_on_cash": list(map(float, rates)),
        "scenarios": [
            comparison(nav, r) | {"annual_rate_bp": int(r * 10_000)}
            for nav in (1_000, 10_000, 20_000, 50_000, 100_000)
            for r in (0, DEMO_RATE)
        ],
        "interest_in_cents_one_day_equal_total_assets": {
            name: allocation(accounts, DEMO_RATE)
            for name, accounts in {
                "single_account": ((100_000, 50_000),),
                "two_accounts_all_cash_in_one": ((50_000, 50_000), (50_000, 0)),
                "two_accounts_identical": ((50_000, 25_000),) * 2,
            }.items()
        },
    }


if __name__ == "__main__":
    print(json.dumps(examples(), indent=2))
