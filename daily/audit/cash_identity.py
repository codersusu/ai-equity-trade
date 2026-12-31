"""A hand-checkable accounting fixture for one fictitious holding, not an exchange.

Amounts are rational USD. Times are integer minutes on a fictional sequence of
sessions. A supplied receipt is an input. A print, a clock or a passing check
never generates a transaction. No data service, routing or signal code.
"""

from dataclasses import dataclass, replace
from fractions import Fraction as F

from . import basket_budget
from .sources import require

DAY = 1440


def price(p):
    require(type(p) is F and p > 0 and (p * 100).denominator == 1, "positive cent price required")


def charge(q, p, multiplier):
    price(p)
    require(
        type(q) is int and q >= 0 and type(multiplier) is int and multiplier in (1, 2),
        "whole units and registered cost required",
    )
    return multiplier * basket_budget.fee(q, p, "protect_fixed")


def needed(q, p, multiplier):
    return q * p + charge(q, p, multiplier)


def capacity(cash, cap, multiplier):
    """Use a known cap. Never pass a future price to size a reservation."""
    require(type(cash) is F and cash >= 0, "nonnegative settled budget")
    price(cap)
    lo, hi = 0, cash // cap + 1
    while hi - lo > 1:
        q = (lo + hi) // 2
        if needed(q, cap, multiplier) <= cash:
            lo = q
        else:
            hi = q
    require(needed(lo, cap, multiplier) <= cash < needed(hi, cap, multiplier), "quantity boundary")
    return lo


@dataclass(frozen=True)
class Evidence:
    """One external terminal receipt. No partial remainder stays active in this case."""

    units: int
    unit_price: F | None
    confirmed: int
    volume_ceiling: int
    eligible: bool
    halted: bool

    def check(self, ceiling, session):
        require(
            type(self.confirmed) is int and self.confirmed >= session,
            "receipt time unknown or early",
        )
        require(
            type(self.units) is int
            and type(self.volume_ceiling) is int
            and 0 <= self.units <= min(self.volume_ceiling, ceiling),
            "size exceeds approved or evidenced quantity",
        )
        if self.units:
            price(self.unit_price)
            require(self.eligible is True and self.halted is False, "no eligibility or halted")
        else:
            require(self.unit_price is None, "miss must have no price")


@dataclass(frozen=True)
class Reserve:
    units: int
    limit: F
    dollars: F
    session: int


@dataclass(frozen=True)
class Due:
    name: str
    amount: F
    created: int


@dataclass(frozen=True)
class Sheet:
    when: int = -1
    multiplier: int = 1
    cash: F = F(1000)
    units: int = 0
    mark: F = F(100)
    held: Reserve | None = None
    claims: tuple[Due, ...] = ()
    fees: F = F(0)
    withheld: F = F(0)
    posted: tuple[str, ...] = ()

    def due(self, key):
        return sum((c.amount for c in self.claims if c.name == key), F(0))

    @property
    def reserved(self):
        return self.held.dollars if self.held else F(0)

    @property
    def free(self):
        return self.cash - self.reserved - self.due("purchase")

    @property
    def equity(self):
        return (
            self.cash
            - self.due("purchase")
            + self.due("sale")
            + self.due("dividend")
            + self.units * self.mark
        )

    def __post_init__(self):
        price(self.mark)
        require(type(self.units) is int and self.units >= 0, "whole shares, no shorts")
        require(type(self.multiplier) is int and self.multiplier in (1, 2), "unknown fee case")
        require(type(self.when) is int and self.when >= -1, "invalid time")
        for value in (self.cash, self.fees, self.withheld, self.free):
            require(type(value) is F and value >= 0, "negative or approximate funds")
        require(len(self.posted) == len(set(self.posted)), "duplicate event")
        require(len({c.name for c in self.claims}) == len(self.claims), "duplicate claim")
        for c in self.claims:
            require(
                c.name in {"purchase", "sale", "dividend"}
                and c.name in self.posted
                and type(c.amount) is F
                and c.amount > 0
                and c.created <= self.when,
                "invalid claim",
            )
        if self.held:
            h = self.held
            require(
                h.units > 0
                and h.dollars == needed(h.units, h.limit, self.multiplier)
                and h.session > self.when,
                "inconsistent reservation",
            )

    def _post(self, when, key, delta=F(0), **changes):
        require(type(when) is int and when > self.when, "time must increase")
        require(key not in self.posted, "event already posted")
        next_sheet = replace(self, when=when, posted=(*self.posted, key), **changes)
        require(next_sheet.equity - self.equity == delta, "equity does not reconcile")
        return next_sheet

    def reserve(self, *, close, ready, submitted, deadline, session, q, reference):
        require(not self.held and "reserve" not in self.posted, "outstanding or used reservation")
        require(
            all(type(t) is int for t in (close, ready, submitted, deadline, session))
            and 0 <= close <= ready <= submitted < deadline < session
            and close // DAY < session // DAY,
            "future reference, missed cutoff or ineligible session",
        )
        price(reference)
        cap = basket_budget.limit(reference)
        require(
            type(q) is int and 0 < q <= capacity(self.free, cap, self.multiplier), "unfunded units"
        )
        h = Reserve(q, cap, needed(q, cap, self.multiplier), session)
        return self._post(submitted, "reserve", held=h)

    def receive(self, receipt):
        h = self.held
        require(h is not None and isinstance(receipt, Evidence), "terminal evidence required")
        receipt.check(h.units, h.session)
        if not receipt.units:
            return self._post(receipt.confirmed, "miss", held=None)
        u, p = receipt.units, receipt.unit_price
        require(p < h.limit, "at or above protection")
        fee = charge(u, p, self.multiplier)
        amount = u * p + fee
        require(amount <= h.dollars, "excess debit")
        claim = Due("purchase", amount, receipt.confirmed)
        return self._post(
            receipt.confirmed,
            "purchase",
            self.units * (p - self.mark) - fee,
            held=None,
            units=self.units + u,
            mark=p,
            fees=self.fees + fee,
            claims=(*self.claims, claim),
        )

    def settle(self, key, *, amount, available, confirmed):
        due = [c for c in self.claims if c.name == key]
        require(
            len(due) == 1 and type(amount) is F and due[0].amount == amount,
            "unknown or incorrect credit/debit",
        )
        require(
            type(available) is int
            and type(confirmed) is int
            and due[0].created < available <= confirmed,
            "unconfirmed or future release",
        )
        payment = -amount if key == "purchase" else amount
        return self._post(
            confirmed,
            "settled_" + key,
            cash=self.cash + payment,
            claims=tuple(c for c in self.claims if c.name != key),
        )

    def split(self, when, new_per_old):
        require(
            not self.held and self.units and not self.due("purchase"), "resolve pending items first"
        )
        require(
            type(new_per_old) is F
            and new_per_old > 0
            and (new_per_old * self.units).denominator == 1,
            "unresolved split entitlement",
        )
        return self._post(
            when, "split", units=int(new_per_old * self.units), mark=self.mark / new_per_old
        )

    def distribution(self, when, per_unit, rate):
        price(per_unit)
        require(
            not self.held
            and self.units
            and not self.due("purchase")
            and per_unit < self.mark
            and type(rate) is F
            and rate in (0, F(3, 10)),
            "check distribution basis",
        )
        gross = self.units * per_unit
        tax = gross * rate
        due = Due("dividend", gross - tax, when)
        return self._post(
            when,
            "dividend",
            -tax,
            mark=self.mark - per_unit,
            withheld=self.withheld + tax,
            claims=(*self.claims, due),
        )

    def sale(self, receipt, *, prior_close, ready, submitted, deadline, session, authorized_units):
        require(
            not self.held and not self.due("purchase") and isinstance(receipt, Evidence),
            "need terminal sale evidence and settled holding",
        )
        require(
            type(authorized_units) is int and 0 < authorized_units <= self.units,
            "insufficient inventory",
        )
        require(
            all(type(t) is int for t in (prior_close, ready, submitted, deadline, session))
            and self.when <= prior_close <= ready <= submitted < deadline < session
            and prior_close // DAY < session // DAY,
            "invalid sale timeline",
        )
        receipt.check(authorized_units, session)
        u, p = receipt.units, receipt.unit_price
        require(u > 0, "positive sale only in this fixture")
        fee = charge(u, p, self.multiplier)
        due = Due("sale", u * p - fee, receipt.confirmed)
        return self._post(
            receipt.confirmed,
            "sale",
            self.units * (p - self.mark) - fee,
            units=self.units - u,
            mark=p,
            fees=self.fees + fee,
            claims=(*self.claims, due),
        )
