"""Settlement-constrained, wholly cash-funded ledger. Each name trades once."""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import math

import numpy as np
import pandas as pd

from market import sessions

CENT = 100
START = 30000.
TAF = .000195
CAT = .000003
SEC = 20.60 / 1e6


@dataclass(frozen=True)
class Scenario:
    name: str
    timing: str = "base"
    commission: bool = True
    free: bool = False
    stress: bool = False
    historical: bool = False
    capital: float = START
    half_fill: bool = False
    outage_loss: bool = False


BASE = Scenario("base")
ALL = [BASE, Scenario("frictionless", free=True), Scenario("no_commission", commission=False),
       Scenario("stress", stress=True), Scenario("late", timing="late"),
       Scenario("stress_late", stress=True, timing="late"),
       Scenario("10k", capital=10000), Scenario("then_settlement", historical=True),
       Scenario("half_size", half_fill=True)]
EXTRA = [Scenario("5s", timing="fast"), Scenario("300s", timing="slow"),
         Scenario("outage_5pct", outage_loss=True)]


def cent(x):
    return math.ceil(x * CENT - 1e-10) / CENT


def commission(q, price):
    return cent(min(.01 * q * price, max(1., .005 * q)))


def economics(q, entry, exit_, sc, stock=False):
    """Friction is measured against raw fill references. No rebates."""
    half_spread, slip = ((4., 6.) if sc.stress else (2., 2.)) if stock else (
        (1., 2.) if sc.stress else (.5, .5))
    if sc.free:
        half_spread, slip = 0., 0.
    penalty = .005 if exit_.outage else 0.
    # An outage is an unobserved exit. No 'zero cost' scenario cures this.
    if exit_.outage and sc.outage_loss:
        penalty = max(penalty, 1 - .95 * entry.price / exit_.price)
    shift = (half_spread + slip) / 10000.
    buy = entry.price * (1 + shift)
    sell = exit_.price * (1 - shift - penalty)
    c1, c2 = (0., 0.) if sc.free or not sc.commission else (
        commission(q, buy), commission(q, sell))
    reg1, reg2 = (0., 0.) if sc.free else (
        cent(CAT * q), cent(CAT * q) + cent(SEC * q * sell) + cent(min(TAF * q, 9.79)))
    gross = q * (exit_.price - entry.price)
    debit, credit = q * buy + c1 + reg1, q * sell - c2 - reg2
    spread = (entry.price + exit_.price) * q * half_spread / 1e4
    impact = (entry.price + exit_.price) * q * slip / 1e4
    outage = penalty * q * exit_.price
    assert abs(gross-spread-impact-outage-c1-c2-reg1-reg2-(credit-debit)) < 1e-6
    return debit, credit, dict(gross=gross, commission=c1+c2, regulatory=reg1+reg2,
                               spread=spread, slip=impact, outage_cost=outage)


def settlement_holiday(day):
    return ((day.month == 10 and day.weekday() == 0 and 8 <= day.day <= 14) or
            (day.month == 11 and (day.day == 11 or (day.day == 12 and day.weekday() == 0))))


@lru_cache(None)
def settlement_dates():
    all_us = sessions("2006-01-03", "2027-01-15").dates
    return all_us[[not settlement_holiday(d) for d in all_us]]


@lru_cache(None)
def settle(day, historical=False):
    n = 1
    if historical and day < pd.Timestamp("2024-05-28"):
        n = 3 if day < pd.Timestamp("2017-09-05") else 2
    candidates = settlement_dates()
    return candidates[candidates.searchsorted(day, side="right") + n - 1]


@dataclass
class Ledger:
    daily: pd.DataFrame
    trades: pd.DataFrame
    missed: pd.DataFrame


def size(order, budget, sc):
    # Only the observable reference and prior-volume cap determine requested shares.
    full = min(int(budget / order.reference), order.cap)
    return full // 2 if sc.half_fill else full


def replay(book, orders, start, end, sc=BASE, slots=1, detail=False, *, stock=None):
    # The registered multi-slot rules trade stocks. Supplemental ETF baskets
    # explicitly use ETF frictions for every leg, including minimum fees.
    if stock is None:
        stock = slots > 1
    cal = book.cal
    dates = cal.dates
    selection = (dates >= pd.Timestamp(start)) & (dates <= pd.Timestamp(end))
    scheduled = defaultdict(list)
    for o in orders:
        if selection[o.day]:
            scheduled[o.day].append(o)
    cash = equity = sc.capital
    pending = defaultdict(float)
    daily, trade, miss = [], [], []
    for i in np.flatnonzero(selection):
        day = dates[i]
        # Include every session even when nothing can be executed that day.
        for due in list(pending):
            if due <= day:
                cash += pending.pop(due)
        assert abs(equity - cash - sum(pending.values())) < 1e-5
        opening_cash = cash
        slice_cash = opening_cash / slots
        orders_i = scheduled.get(i, [])
        assert len(orders_i) <= slots and len(set(o.symbol for o in orders_i)) == len(orders_i)
        assert cal.full[i] or not orders_i
        pnl = deployed = 0.
        fills = 0
        for o in orders_i:
            assert o.decide <= o.entry < o.exit < 390 and o.reference > 0
            q = size(o, .90*slice_cash, sc)
            why = None
            if q <= 0:
                why = "cash_or_size"
            else:
                first = book.fill(o, True, sc.timing)
                if first is None:
                    why = "missing_entry"
                else:
                    # Reject an unaffordable order without changing its size at the fill.
                    debit, _, _ = economics(q, first, first, sc, stock)
                    if debit > slice_cash:
                        why = "exceeds_budget"
            if why:
                miss.append((day, o.symbol, o.entry, why))
                continue
            last = book.fill(o, False, sc.timing)
            assert first.second < last.second <= 23400
            debit, credit, cost = economics(q, first, last, sc, stock)
            assert debit <= slice_cash + 1e-7
            cash -= debit
            pending[settle(day, sc.historical)] += credit
            pnl += credit - debit
            fills += 1
            notional = q * first.price
            deployed += notional
            low, gaps = book.adverse(o, first, last) if detail else (np.nan, 0)
            trade.append(dict(date=day, symbol=o.symbol, qty=q, budget_cash=slice_cash,
                              decision_min=o.decide, entry_plan_min=o.entry, exit_plan_min=o.exit,
                              entry_sec=first.second, exit_sec=last.second,
                              entry=first.price, exit=last.price, outage=int(last.outage),
                              reference=o.reference, score=o.score, notional=notional, **cost,
                              pnl=credit-debit, gross_bp=cost["gross"]/notional*1e4,
                              net_bp=(credit-debit)/notional*1e4,
                              contribution=(credit-debit)/equity,
                              mae_bp=min(0., (min(low, last.price)/first.price-1)*1e4) if detail else np.nan,
                              gaps=gaps, entry_participation_pct=100*q/first.volume,
                              exit_participation_pct=100*q/last.volume))
        assert cash >= -1e-6 and equity + pnl > 0
        daily.append((day, equity, opening_cash, pnl, pnl/equity, len(orders_i),
                      fills, deployed/equity))
        equity += pnl
        assert abs(equity - cash - sum(pending.values())) < 1e-5
    d = pd.DataFrame(daily, columns=["date", "nav", "settled", "pnl", "ret",
                                     "orders", "fills", "exposure"]).set_index("date")
    return Ledger(d, pd.DataFrame(trade), pd.DataFrame(miss, columns=[
        "date", "symbol", "entry_min", "reason"]))
