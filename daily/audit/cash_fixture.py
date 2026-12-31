"""Replay a finite artificial cash ledger with exact amounts. All confirmations invented."""

import json
from decimal import Decimal
from fractions import Fraction as F

from . import basket_budget
from .cash_identity import DAY, Evidence, Sheet, capacity, needed
from .sources import ROOT, digest, require

PLAN = ROOT / "spec" / "cash_fixture.json"
RESULT = ROOT / "evidence" / "cash_fixture.json"
CHECK_CAP = basket_budget.limit(F("97.50"))
BUY = {
    "close": 16 * 60,
    "ready": 16 * 60 + 5,
    "submitted": 17 * 60,
    "deadline": DAY + 9 * 60 + 20,
    "session": DAY + 9 * 60 + 30,
    "q": 9,
    "reference": F(100),
}
SELL = {
    "prior_close": 3 * DAY + 16 * 60,
    "ready": 3 * DAY + 16 * 60 + 5,
    "submitted": 3 * DAY + 17 * 60,
    "deadline": 4 * DAY + 9 * 60 + 20,
    "session": 4 * DAY + 9 * 60 + 30,
    "authorized_units": 18,
}
ENTRY = Evidence(9, F(100), BUY["session"] + 1, 9, True, False)
EXIT = Evidence(18, F("49.50"), SELL["session"] + 1, 18, True, False)


def usd(x):
    """For the terminating amounts in this fixture only. No rounded comparisons."""
    a = Decimal(x.numerator) / Decimal(x.denominator)
    require(F(a) == x, "illustration needs exact decimal presentation")
    return format(a, "f")


def report(s):
    out = {
        "session": s.when // DAY if s.when >= 0 else None,
        "minute": s.when % DAY if s.when >= 0 else None,
        "units": s.units,
    }
    out.update(
        {
            k: usd(getattr(s, k))
            for k in ("cash", "reserved", "mark", "fees", "withheld", "free", "equity")
        }
    )
    out.update({key + "_due": usd(s.due(key)) for key in ("purchase", "sale", "dividend")})
    if "sale" in s.posted:
        out["units_that_fit_other_reference"] = capacity(s.free, CHECK_CAP, s.multiplier)
    return out


def release(s, name, when):
    # No release from an unverified date. Here both fields are supplied deliberately.
    return s.settle(name, amount=s.due(name), available=when - 1, confirmed=when)


def states(multiplier, rate):
    start = Sheet(multiplier=multiplier)
    reserve = start.reserve(**BUY)
    buy = reserve.receive(ENTRY)
    paid = release(buy, "purchase", 2 * DAY + 8 * 60)
    split = paid.split(2 * DAY + 9 * 60, F(2))
    ex = split.distribution(3 * DAY + 9 * 60, F("0.50"), rate)
    sale = ex.sale(EXIT, **SELL)
    t1 = 5 * DAY + 8 * 60
    t2 = 5 * DAY + 15 * 60
    available = release(sale, "sale", t1)
    final = release(available, "dividend", t2)
    dividend_first = release(sale, "dividend", t1)
    reverse = release(dividend_first, "sale", t2)
    require(report(reverse) == report(final), "credit order changes terminal balances")
    require(
        final.free == start.cash - final.fees - final.withheld == final.equity
        and final.units == 0
        and not final.claims,
        "incomplete ledger",
    )
    return {
        "start": start,
        "held": reserve,
        "purchase": buy,
        "purchase_paid": paid,
        "split": split,
        "ex": ex,
        "sold": sale,
        "sale_credit": available,
        "both": final,
        "reverse_dividend_first": dividend_first,
        "reverse_both": reverse,
    }


def terminal_examples():
    held = Sheet().reserve(**BUY)
    cheap = Evidence(9, F(90), ENTRY.confirmed, 11, True, False)
    partial = Evidence(6, F(100), ENTRY.confirmed, 6, True, False)
    zero = Evidence(0, None, ENTRY.confirmed, 0, False, True)
    return {
        "no_report_yet": report(held),
        "confirmed_miss": report(held.receive(zero)),
        "confirmed_six_with_balance_cancelled": report(held.receive(partial)),
        "lower_price_still_nine": report(held.receive(cheap)),
        "invalid_quantity_sized_from_actual_price": capacity(F(1000), F(90), 1),
    }


def audit():
    return {
        "scope": "Fictitious receipts, exact USD amounts. Not an account, price model, strategy test or execution report.",
        "spec_sha256": digest(PLAN),
        "other_reference_protected": usd(CHECK_CAP),
        "other_reference_ten_units_all_in": {str(k): usd(needed(10, CHECK_CAP, k)) for k in (1, 2)},
        "branches": terminal_examples(),
        "cases": {
            f"costs_{n}x_withholding_{rate}pct": {
                k: report(v) for k, v in states(n, F(rate, 100)).items()
            }
            for n in (1, 2)
            for rate in (0, 30)
        },
    }


if __name__ == "__main__":
    require(audit() == json.loads(RESULT.read_bytes()), "synthetic reconciliation changed")
    print("Verified four cash and fee cases, two credit orders, separate terminal scenarios.")
