"""Frozen long-only instructions. Each signal reads completed bars only."""
from collections import defaultdict

import numpy as np
import pandas as pd

from market import FUNDS, Intent, prior_and_close


def rolling(values, full, window, stat="mean", minimum=None):
    """Lag by one full exchange session; missing days still take up a slot."""
    x = pd.Series(values, dtype=float)
    w = x.loc[full].shift().rolling(window, min_periods=minimum or window)
    return getattr(w, stat)().reindex(x.index).to_numpy()


def fixed(cal, name, reference, entry, exit_, mask=None):
    valid = cal.full & np.isfinite(reference)
    if mask is not None:
        valid &= mask
    return [Intent(i, name, entry-1, entry, exit_, reference[i])
            for i in np.flatnonzero(valid)]


def band(cal, bars, previous):
    """First qualifying entry, then first observed stop; cap at one purchase."""
    price = (bars.high + bars.low + bars.close) / 3.
    num = np.cumsum(price * bars.volume, axis=1)
    den = np.cumsum(bars.volume, axis=1)
    anchor = np.maximum(bars.open[:, 0], previous)
    start = np.zeros(len(cal.dates), dtype=int)
    stop = np.zeros_like(start)
    ref = np.zeros_like(start, dtype=float)
    for k in range(30, 361, 30):
        quote = bars.close[:, k-1]
        change = np.abs(quote / bars.open[:, 0] - 1)
        level = anchor * (1 + rolling(change, cal.full, 14))
        vwap = num[:, k-1] / den[:, k-1]
        # np.maximum, not fmax: missing history or a gap invalidates the test.
        strong = quote > np.maximum(level, vwap)
        stop[(start > 0) & (stop == 0) & ~strong] = k + 1
        new = (start == 0) & strong & cal.full
        start[new], ref[new] = k + 1, quote[new]
    return [Intent(i, "SPY", start[i]-1, start[i], stop[i] or 385, ref[i])
            for i in np.flatnonzero(start)]


def spy(book, previous=None, events=None):
    cal, b = book.cal, book.bars["SPY"]
    if previous is None:
        previous, _ = prior_and_close("SPY", cal.dates)
    if events is None:
        events = pd.read_csv("fomc.csv", parse_dates=["date"]).date
    morning = b.close[:, 29]
    afternoon = b.close[:, 359]
    opening = b.open[:, 0]
    signals = {
        "A.G": fixed(cal, "SPY", afternoon, 361, 385, morning > previous),
        "A.H": fixed(cal, "SPY", afternoon, 361, 385, afternoon > previous),
        "A.V": band(cal, b, previous),
        "A.R": fixed(cal, "SPY", morning, 31, 385,
                     (opening <= .99 * previous) & (morning > opening)),
        "A.F": fixed(cal, "SPY", b.close[:, 3], 5, 260, cal.dates.isin(events)),
    }
    late = fixed(cal, "SPY", afternoon, 361, 385)
    long = fixed(cal, "SPY", morning, 31, 385)
    controls = {"A.G": late, "A.H": late, "A.V": long, "A.R": long,
                "A.F": fixed(cal, "SPY", b.close[:, 3], 5, 260)}
    return signals, controls


def screens(book):
    cal = book.cal
    signals = {"B.S": [], "B.L": []}
    first, hour = [], []
    names = sorted(FUNDS)
    for s in names:
        prev, _ = prior_and_close(s, cal.dates)
        p0, p1, p2, p3 = (book.prior(s, m) for m in (1, 30, 60, 360))
        first.append(p0)
        hour.append(p2)
        for k, condition in (("G", p1 > prev), ("H", p3 > prev)):
            mask = condition & np.isfinite(p3) & cal.full
            signals[f"B.{k}.{s}"] = [Intent(i, s, 360, 360, 385, p3[i])
                                       for i in np.flatnonzero(mask)]
    hour = np.column_stack(hour)
    r = hour / np.column_stack(first) - 1
    for i in np.flatnonzero(np.isfinite(r).all(1) & cal.full):
        if (r[i] > 0).all():
            j = r[i].argmax()
            signals["B.S"].append(Intent(i, names[j], 60, 60, 385, hour[i, j],
                                        score=r[i, j]))
        elif (r[i] > 0).sum() == 2 and (r[i] < 0).sum() == 1:
            j = r[i].argmin()
            signals["B.L"].append(Intent(i, names[j], 60, 60, 150, hour[i, j],
                                        score=-r[i, j]))
    return signals


def panel(book, *, breakout_ratio=2., breakout_slots=3):
    """Defaults are frozen. Only the diagnostic stability run varies X."""
    cal = book.cal
    market = book.bars["SPY"]
    rm = market.close[:, 29] / market.open[:, 0] - 1
    rm[np.isfinite(market.close[:, :30]).sum(1) < 24] = np.nan
    pool = {tag: defaultdict(list) for tag in ["C.X", "C.Y", "C.Z"]}
    for name in sorted(set(book.bars) - set(FUNDS)):
        b = book.bars[name]
        opened = b.open[:, 0]
        present = np.isfinite(b.close[:, :30])
        eligible = (present[:, :5].all(1) & (present[:, :15].sum(1) >= 12))
        dv = np.nansum(b.close[:, :15] * b.volume[:, :15], axis=1)
        dv[~eligible] = np.nan
        rel = dv / rolling(dv, cal.full, 20, "median", 16)
        breakout = ((b.close[:, 4] > opened) &
                    (b.close[:, 14] > np.max(b.high[:, :5], axis=1)) & (rel >= breakout_ratio))
        lag = rm - (b.close[:, 29] / opened - 1)
        shock = (lag >= .01) & (present.sum(1) >= 24)
        slot = rolling(b.close[:, 389]/b.open[:, 360]-1, cal.full, 20, "mean", 16)
        for tag, minute, end, keep, score in [
                ("C.X", 15, 385, breakout, rel),
                ("C.Y", 30, 60, shock, lag),
                ("C.Z", 360, 385, slot > 0, slot)]:
            ref = b.close[:, minute-1]
            cap = np.floor(.01*np.nansum(b.volume[:, minute-5:minute], axis=1))
            for i in np.flatnonzero(keep & (ref >= 10) & cal.full & (cap >= 1)):
                pool[tag][i].append(Intent(i, name, minute, minute+1, end,
                                           ref[i], int(cap[i]), score[i]))
    return {tag: [o for i in sorted(days)
                  for o in sorted(days[i], key=lambda x: (-x.score, x.symbol))
                  [:(breakout_slots if tag=="C.X" else 3)]]
            for tag, days in pool.items()}
