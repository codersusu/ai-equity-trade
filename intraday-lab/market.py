"""Exchange days, normalized price histories and execution clocks.

US times in intents are whole minutes after the 09:30 ET open. Recorded
execution times are seconds after 09:30. No interpolation or backward fills.
"""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import exchange_calendars as xc
import numpy as np
import pandas as pd

from sources import RAW, FIELDS, FUNDS, LAST, yahoo

CACHE = Path(".cache")
OUT = Path("results")
MINUTES = 390


@dataclass(frozen=True, slots=True)
class Calendar:
    dates: pd.DatetimeIndex
    full: np.ndarray

    def before(self, end):
        n = self.dates.searchsorted(pd.Timestamp(end), side="right")
        return Calendar(self.dates[:n], self.full[:n])


@lru_cache(None)
def sessions(start, end, venue="XNYS"):
    # Calendar boundaries also include dates with no vendor records.
    cal = xc.get_calendar(venue, start="2006-01-01" if venue == "XNYS"
                          else "2024-01-01", end="2027-01-31")
    d = cal.sessions_in_range(start, end)
    partial = cal.early_closes.union(cal.late_opens)
    return Calendar(d, ~d.isin(partial))


def prior_and_close(symbol, dates):
    daily = yahoo(RAW / f"{symbol}_1d.json")
    if daily.loc[dates.min():dates.max()].split.ne(1).any():
        raise ValueError(f"{symbol} requires an explicit split treatment")
    frame = daily.reindex(dates)
    prev = frame.close.shift(1) - frame.dividend
    return prev.to_numpy(), frame.close.to_numpy()


def valid_ohlc(frame, require_volume=True):
    o, h, low, c, v = (frame[k].to_numpy() for k in FIELDS)
    ok = np.isfinite(o + h + low + c) & (low > 0) & (h >= np.maximum(o, c))
    ok &= low <= np.minimum(o, c)
    if require_volume:
        ok &= np.isfinite(v) & (v > 0)
    return ok


@dataclass(frozen=True, slots=True)
class Bars:
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    volume: np.ndarray

    def first(self, n):
        return Bars(*(getattr(self, col)[:n] for col in FIELDS))


def make_bars(a, cal):
    """Only keep completed full-length sessions; quarantine conflicting keys."""
    t = a.index
    day = cal.dates.get_indexer(t.normalize())
    minute = (t.hour.to_numpy().astype(int) * 60 + t.minute.to_numpy() - 570)
    valid = (day >= 0) & (minute >= 0) & (minute < MINUTES) & cal.full[day]
    if ((t.second != 0) & valid).any():
        raise ValueError("A minute source has non-minute timestamps")
    a = a.loc[valid, FIELDS].copy()
    a["i"] = day[valid]
    a["m"] = minute[valid]
    size = len(a)
    a = a.drop_duplicates()
    exact = size - len(a)
    conflict = a.duplicated(["i", "m"], keep=False)
    ok = valid_ohlc(a)
    good = a.loc[ok & ~conflict]
    arr = np.full((len(FIELDS), len(cal.dates), MINUTES), np.nan)
    for k, col in enumerate(FIELDS):
        arr[k, good.i.values, good.m.values] = good[col].values
    counts = np.isfinite(arr[0]).sum(1)
    quality = dict(rows=size, exact_dup=exact, conflicting_rows=int(conflict.sum()),
                   invalid_rows=int((~ok).sum()), full_sessions=int(cal.full.sum()),
                   absent=int(((counts == 0) & cal.full).sum()),
                   incomplete=int(((counts > 0) & (counts < MINUTES)).sum()),
                   valid_minutes=len(good), expected=int(cal.full.sum() * MINUTES),
                   coverage_pct=len(good) / cal.full.sum() / MINUTES * 100)
    return Bars(*arr), quality


def spy_history():
    cal = sessions("2007-01-01", "2026-03-31")
    frame = pd.read_csv(RAW / "spy.csv.gz", parse_dates=["timestamp"], index_col="timestamp")
    bars, q = make_bars(frame, cal)
    return cal, {"SPY": bars}, [dict(source="A", symbol="SPY", **q)]


def stock_history():
    cal = sessions("2025-03-28", "2026-09-28")
    files = [RAW / f"twenty{k}.parquet" for k in [0, 1]]
    data = pd.read_parquet(files, columns=["symbol", "timestamp"] + FIELDS)
    data.index = pd.DatetimeIndex(data.pop("timestamp")).tz_convert("America/New_York").tz_localize(None)
    by_name, rows = {}, []
    for name, a in data.groupby("symbol", sort=True):
        by_name[name], q = make_bars(a, cal)
        rows.append(dict(source="C", symbol=name, **q))
    assert set(by_name) == set(pd.read_csv("stocks.csv").symbol).union(FUNDS)
    return cal, by_name, rows


@dataclass(frozen=True, slots=True)
class Intent:
    day: int
    symbol: str
    decide: int  # boundary after observing all required signals
    entry: int   # nominal order time
    exit: int    # nominal chosen exit, may follow a later stopping rule
    reference: float
    cap: int = 10**9
    score: float = 0.0


@dataclass(frozen=True, slots=True)
class Fill:
    price: float
    second: int
    volume: float = np.nan
    outage: bool = False


class MinuteBook:
    def __init__(self, cal, bars):
        self.cal, self.bars = cal, bars

    def fill(self, order, buy, timing):
        bar = self.bars[order.symbol]
        day = order.day
        m = order.entry if buy else order.exit
        if timing == "late":
            m += 4 if buy else 2
        if not buy:
            while m < MINUTES and not np.isfinite(bar.open[day, m]):
                m += 1
        if m >= MINUTES:
            raise ValueError(f"No exit price {self.cal.dates[day]} {order.symbol}")
        price = bar.open[day, m]
        if not np.isfinite(price):
            return None
        return Fill(price, m * 60, bar.volume[day, m])

    def adverse(self, order, start, end):
        # Exclude exit bar. Its low could occur after the sale.
        lows = self.bars[order.symbol].low[order.day, start.second//60:end.second//60]
        return np.nanmin(lows), int(np.isnan(lows).sum())


class Screens:
    """Read the recorded prices as observed; calendar alignment is explicit."""
    def __init__(self, table, cal, close):
        self.cal = cal
        self.close = close
        self.raw = {}
        self.audit = []
        start = ((cal.dates + pd.Timedelta(hours=9, minutes=30)).asi8 // 10**9)
        self.starts = start
        t = table.index.as_unit("ns").asi8
        if not table.index.is_monotonic_increasing or not table.index.is_unique:
            raise ValueError("screen times must be sorted and unique")
        if (t % 10**9).any():
            raise ValueError("fractional seconds in screen records")
        t = t // 10**9
        select = cal.dates.get_indexer(table.index.normalize())
        inside = ((select >= 0) & cal.full[select] & (t >= start[select]) &
                  (t < start[select] + MINUTES * 60))
        for symbol in FUNDS:
            px = table[symbol].to_numpy()
            valid = inside & np.isfinite(px) & (px > 0)
            self.raw[symbol] = t[valid], px[valid]
            count = np.bincount(select[valid], minlength=len(start))
            for year in cal.dates.year.unique():
                i = (cal.dates.year == year) & cal.full
                self.audit.append(dict(symbol=symbol, year=year, full_days=i.sum(),
                                       empty_days=(count[i] == 0).sum(), rows=count[i].sum(),
                                       median_records=np.median(count[i])))

    def prior(self, symbol, minute):
        """As-of screen strictly before decision, never use a later update."""
        t, p = self.raw[symbol]
        cutoff = self.starts + 60 * minute
        idx = np.searchsorted(t, cutoff, side="left") - 1
        prev = np.searchsorted(t, cutoff - 60, side="left")
        result = np.full(len(cutoff), np.nan)
        for k in np.flatnonzero((idx >= 0) & self.cal.full):
            if (t[idx[k]] >= cutoff[k] - 12 and prev[k] < idx[k]
                    and np.ptp(p[prev[k]:idx[k]+1]) > 0):
                result[k] = p[idx[k]]
        return result

    def fill(self, order, buy, timing):
        t, p = self.raw[order.symbol]
        base = self.starts[order.day]
        offset = {"base": 15, "late": 60, "fast": 5, "slow": 300}[timing]
        second = min(60 * (order.entry if buy else order.exit) + offset, 389 * 60)
        j = np.searchsorted(t, base + second)
        if j < len(t) and t[j] < base + MINUTES * 60:
            if buy and t[j] > base + second + 12:
                return None
            return Fill(p[j], int(t[j] - base))
        if buy:
            return None
        proxy = self.close[order.symbol][order.day]
        if not np.isfinite(proxy):
            raise ValueError(f"No last resort valuation for {order}")
        return Fill(proxy, 23400, outage=True)

    def adverse(self, order, start, end):
        t, p = self.raw[order.symbol]
        base = self.starts[order.day]
        i, j = np.searchsorted(t, base + np.array([start.second, end.second]))
        return p[i:j].min(), int((np.diff(t[i:j]) > 12).sum())


def screen_history(end=LAST):
    from snapshot_io import build
    path = CACHE / "screens.parquet"
    if not path.exists():
        build().to_parquet(path)
    table = pd.read_parquet(path)
    cal = sessions("2020-02-01", end)
    close = {s: prior_and_close(s, cal.dates)[1] for s in FUNDS}
    return Screens(table, cal, close)
