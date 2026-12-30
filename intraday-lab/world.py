"""Indicative local hourly comparisons. Incomplete round trips stay explicit."""
import numpy as np
import pandas as pd

from account import Ledger
from market import RAW, sessions, valid_ohlc, yahoo

# calendar, first local bar, exit bar, assumed round-trip costs in bp
MARKETS = {
    "SPY": ("XNYS", "09:30", "15:30", 3),
    "QQQ": ("XNYS", "09:30", "15:30", 3),
    "IWM": ("XNYS", "09:30", "15:30", 3),
    "XIU.TO": ("XTSE", "09:30", "15:30", 10),
    "EXS1.DE": ("XETR", "09:00", "17:00", 16),
    "ISF.L": ("XLON", "08:00", "16:00", 16),
    "1321.T": ("XTKS", "09:00", "15:00", 22),
    "2800.HK": ("XHKG", "09:30", "15:30", 24),
    "STW.AX": ("XASX", "10:00", "15:00", 24),
}


def sample(name, start, end):
    venue, opening, close, cost = MARKETS[name]
    cal = sessions(start, end, venue)
    dates = cal.dates
    df = yahoo(RAW / f"{name}_60m.json")
    def at(tm, hours=0):
        hh, mm = map(int, tm.split(":"))
        return df.reindex(dates + pd.Timedelta(hours=hh + hours, minutes=mm))
    signal, buy, sell = at(opening), at(opening, 2), at(close)
    can_see = valid_ohlc(signal, False) & cal.full
    can_buy = valid_ohlc(buy)
    can_sell = valid_ohlc(sell)
    # All selected exits are at the last continuous trading bar. Later
    # after-hours, closing-auction and synthetic records are inadmissible.
    audit = dict(symbol=name, period_start=start, period_end=end,
                 days=len(dates), full=cal.full.sum(), signal_available=can_see.sum(),
                 signal_no_volume=(can_see & ~valid_ohlc(signal)).sum(),
                 entry_unusable=(cal.full & ~can_buy).sum(),
                 exit_unusable=(cal.full & ~can_sell).sum(), cost_bp=cost)
    direction = np.sign(signal.close.to_numpy()-signal.open.to_numpy())
    return dates, audit, direction, can_see, can_buy, can_sell, buy, sell


def simulate(name, side, inputs, mode="base"):
    dates, audit, direction, can_see, can_buy, can_sell, buy, sell = inputs
    cost = audit["cost_bp"] * {"frictionless": 0., "stress": 2.}.get(mode, 1.)
    orders = can_see & (direction == (1 if side == "U" else -1))
    if mode == "price_only":
        can_buy, can_sell = valid_ohlc(buy, False), valid_ohlc(sell, False)
    filled = orders & can_buy
    complete = filled & can_sell
    bad = filled & ~can_sell
    i = np.flatnonzero(filled)
    r = np.zeros(len(dates))
    r[complete] = sell.open.values[complete] / buy.open.values[complete] - 1
    # Missing exit: explicitly mark gross return unknown (base ledger
    # uses zero provisional price change, still charges the round trip).
    if mode == "outage_5pct":
        r[bad] = -.05
    gross = r[i] * 1e4
    gross[bad[i]] = np.nan
    r[filled] -= cost/1e4
    trades = pd.DataFrame(dict(date=dates[i], symbol=name, outage=bad[i].astype(int),
                               gross_bp=gross, net_bp=r[i]*1e4, contribution=r[i]))
    d = pd.DataFrame(dict(ret=r, orders=orders.astype(int), fills=filled.astype(int),
                          exposure=filled.astype(float)), index=dates).rename_axis("date")
    miss = pd.DataFrame(dict(date=dates[orders & ~can_buy], reason="missing_hourly_entry"))
    return Ledger(d, trades, miss)
