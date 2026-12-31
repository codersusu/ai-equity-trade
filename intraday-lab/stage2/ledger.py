"""Cash-only execution. Signals, scheduled fills and account state are separate.

A plan fixes symbol, times and observable size inputs. Price observations
are used only by the fill simulator, never to resize a desired order (the
explicit partial-fill scenario may reduce actual execution).
"""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
import math

import numpy as np
import pandas as pd

from pools import GROUPS
from account import CAT, SEC, TAF, Ledger, cent, commission, settle
from market import sessions

CAL = sessions("2014-12-01", "2026-03-31")
WINDOWS = {
    "develop": ("2015-01-01", "2019-12-31"),
    "validate": ("2020-01-01", "2022-12-31"),
    "test": ("2023-01-01", "2026-03-31"),
    "full": ("2015-01-01", "2026-03-31"),
}
ETF_CLASS = {s: k for k, tickers in GROUPS.items() for s in tickers}
CORE = (.5, .5, 1., 2.)
SECTOR = (1., 1., 3., 3.)
OTHER = (1.5, 1.5, 4., 4.)
STOCK = (2., 2., 4., 6.)
TIER = dict(core=CORE, sector=SECTOR, style=SECTOR, industry=OTHER, overseas=OTHER,
            reference=OTHER, stock=STOCK)
CASES = ("base", "free", "zero_commission", "stress", "late", "stress_late",
         "10k", "historical", "half", "partial", "outage5", "stock15")
MULTI = {"P.add", "P.drop"}


@dataclass(frozen=True, slots=True)
class Plan:
    day: int
    symbol: str
    decide: int  # minutes elapsed since 09:30
    entry: int
    exit: int
    reference: float
    cap: int
    score: float = 0.
    group: str = ""
    event: str = ""
    liquidity: float = np.nan

    def __post_init__(self):
        if not (CAL.full[self.day] and 0 <= self.decide < self.entry < self.exit < 390):
            raise ValueError(f"Bad plan clock: {self}")
        if self.cap < 0 or not np.isfinite(self.reference) or self.reference <= 0:
            raise ValueError(f"Bad size reference: {self}")


@dataclass(frozen=True, slots=True)
class PrintPair:
    buy: float
    buy_volume: float
    sell: float
    sell_volume: float
    sold: int  # 390 marks an unresolved exit, never an executed auction


@dataclass(frozen=True, slots=True)
class Observation:
    plan: Plan
    base: PrintPair
    late: PrintPair


def prepare(plans, get_pair):
    """Call only after signal selection and ranking."""
    return [Observation(p, get_pair(p, False), get_pair(p, True)) for p in plans]


def slots_for(name):
    if name.startswith(("X.", "N.")) or name in MULTI:
        return 3
    family, _, key = name.partition(".")
    if family in {"M", "V", "F"} and key in GROUPS:
        return len(GROUPS[key])
    return 1


def costs(q, print_, case, category):
    side = TIER[category]
    half, slide = side[2:] if case in {"stress", "stress_late"} else side[:2]
    if case == "stock15" and category == "stock":
        half, slide = 6., 9.
    if case == "free":
        half, slide = 0., 0.
    enter, leave = print_.buy, print_.sell
    gap = print_.sold == 390
    haircut = .005 if gap else 0.
    if gap and case == "outage5":
        haircut = max(haircut, 1-.95*enter/leave)
    extra = .001 if case == "partial" and q > .01*print_.sell_volume else 0.
    shift = (half+slide)*1e-4
    buy = enter*(1+shift)
    sell = leave*(1-shift-extra-haircut)
    c1, c2 = (0., 0.) if case in {"free", "zero_commission"} else (
        commission(q, buy), commission(q, sell))
    r1, r2 = (0., 0.) if case == "free" else (
        cent(CAT*q), cent(CAT*q)+cent(SEC*q*sell)+cent(min(TAF*q, 9.79)))
    debit = q*buy+c1+r1
    credit = q*sell-c2-r2
    gross = q*(leave-enter)
    spread = q*(enter+leave)*half*1e-4
    slip = q*((enter+leave)*slide*1e-4+extra*leave)
    outage = haircut*q*leave
    assert abs(gross-spread-slip-outage-c1-c2-r1-r2-(credit-debit)) < 1e-6
    return debit, credit, (gross, c1+c2, r1+r2, spread, slip, outage)


@lru_cache(None)
def window_days(which):
    start, end = WINDOWS[which]
    return np.flatnonzero((CAL.dates >= start) & (CAL.dates <= end))


@lru_cache(None)
def due(historical):
    return CAL.dates.searchsorted([settle(d, historical) for d in CAL.dates], side="left")


TRADE = ("date symbol group event decide entry_plan exit_plan entry_min exit_min requested qty "
         "outage notional gross commission regulatory spread slip outage_cost pnl gross_bp net_bp "
         "contribution buy_pct sell_pct score liquidity").split()
DAY = "date nav settled pnl ret orders fills exposure".split()
MISSED = "date symbol entry_min reason".split()


def replay(observations, slots, which, case="base"):
    return replay_days(observations, slots, case, CAL.dates, window_days(which), due(case == "historical"))


def replay_days(observations, slots, case, dates, select, settle_idx, *, uniform_tier=None):
    """Same cash calculation on an explicit sequence of exchange days."""
    if case not in CASES:
        raise ValueError(case)
    scheduled = defaultdict(list)
    for x in observations:
        if select[0] <= x.plan.day <= select[-1]:
            scheduled[x.plan.day].append(x)
    cash = equity = 10_000. if case == "10k" else 30_000.
    pending = defaultdict(float)
    trade, days, miss = [], [], []
    delayed = case in {"late", "stress_late"}
    for i in select:
        day = dates[i]
        cash += pending.pop(i, 0.)
        assert abs(equity-cash-sum(pending.values())) < 1e-5
        opening_cash = cash
        slice_cash = opening_cash/slots
        todays = scheduled.get(i, [])
        assert len(todays) <= slots and len({x.plan.symbol for x in todays}) == len(todays)
        pnl = deployed = 0.
        fills = 0
        for obs in todays:
            p = obs.plan
            requested = min(int(.90*slice_cash/p.reference), p.cap)
            q = requested//2 if case == "half" else requested
            pair = obs.late if delayed else obs.base
            why = ""
            if q <= 0:
                why = "size"
            elif not math.isfinite(pair.buy):
                why = "missing_entry"
            elif case == "partial":
                q = min(q, int(.01*pair.buy_volume))
                if not q:
                    why = "thin"
            if why:
                miss.append((day, p.symbol, p.entry, why))
                continue
            bought = p.entry+(4 if delayed else 0)
            assert bought < p.exit+(2 if delayed else 0) <= pair.sold <= 390
            assert pair.buy > 0 and pair.sell > 0 and pair.buy_volume > 0
            assert pair.sold == 390 or pair.sell_volume > 0
            # The post-study ETF comparison may explicitly equalize the
            # spread/impact tier. The original account always uses its map.
            category = ETF_CLASS.get(p.symbol, "stock") if uniform_tier is None else uniform_tier
            debit, credit, fees = costs(q, pair, case, category)
            if debit > slice_cash:
                miss.append((day, p.symbol, p.entry, "budget"))
                continue
            cash -= debit
            pending[settle_idx[i]] += credit
            gross = fees[0]
            net = credit-debit
            notional = q*pair.buy
            deployed += notional
            pnl += net
            fills += 1
            trade.append((day, p.symbol, p.group, p.event, p.decide, p.entry, p.exit,
                          bought, pair.sold, requested, q, int(pair.sold == 390), notional,
                          *fees, net, gross/notional*1e4, net/notional*1e4, net/equity,
                          100*q/pair.buy_volume, 100*q/pair.sell_volume, p.score, p.liquidity))
        assert cash >= -1e-6 and equity+pnl > 0 and deployed <= opening_cash + 1e-5
        days.append((day, equity, opening_cash, pnl, pnl/equity, len(todays), fills, deployed/equity))
        equity += pnl
        assert abs(equity-cash-sum(pending.values())) < 1e-5
    return Ledger(pd.DataFrame(days, columns=DAY).set_index("date"),
                  pd.DataFrame(trade, columns=TRADE), pd.DataFrame(miss, columns=MISSED))
