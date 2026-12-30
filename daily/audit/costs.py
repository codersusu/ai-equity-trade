"""Static arithmetic only. An assumed order count is not an observed turnover rate."""

from decimal import Decimal as D

from .sources import require

BALANCES = (1_000, 10_000, 100_000)
PER_YEAR = (4, 12, 52)


def commission(shares: int, price: D) -> D:
    """US whole share illustration. Fixed per-share fee with minimum and cap."""
    require(isinstance(shares, int) and shares > 0 and price > 0, "positive whole shares only")
    return min(price * shares * D("0.01"), max(D(1), shares * D("0.005")))


def friction(balance, changes_per_year, extra_bp="5"):
    """Ten 8% slots plus 20% cash. Replace two slots at each change, flat prices."""
    require(balance > 0 and changes_per_year >= 0 and D(extra_bp) >= 0, "negative input")
    price = D(40)
    order_value = D(balance) * D("0.08")
    shares = order_value / price
    require(shares == int(shares), "illustration requires whole lots")
    tickets = 4 * changes_per_year  # two sells, two buys
    traded = tickets * order_value
    fees = commission(int(shares), price) * tickets
    other = traded * D(extra_bp) / 10000
    return {
        "orders": tickets,
        "shares_per_order": int(shares),
        "annual_buy_plus_sell_usd": str(traded),
        "commissions_usd": str(fees),
        "assumed_friction_usd": str(other),
        "cost_bp_of_start": str((fees + other) * 10000 / balance),
    }


def audit():
    return {
        "assumptions": {
            "price_usd": 40,
            "slot_weight_pct": 8,
            "slots": 10,
            "replaced_slots": 2,
            "assumed_one_way_noncommission_bp": 5,
            "constant_prices": True,
        },
        "scenarios": {str(b): {str(n): friction(b, n) for n in PER_YEAR} for b in BALANCES},
        "annual_data_cost_bp_of_start": {
            str(fee): {str(b): str(D(fee) * 10000 / b) for b in BALANCES} for fee in (299, 499)
        },
    }
