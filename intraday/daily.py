"""Frozen D/F auction proxies in local currency. See PLAN.md, second family."""

import json
from pathlib import Path

import exchange_calendars as xcals
import numpy as np
import pandas as pd

START, END = "2009-01-01", "2025-12-31"
SECTORS = ("XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY")
# Exchange session calendar, local currency, round trip in basis points.
MARKETS = {
    **{symbol: ("XNYS", "USD", 4) for symbol in ("SPY", "QQQ", "IWM")},
    "XIU.TO": ("XTSE", "CAD", 10),
    "EXS1.DE": ("XETR", "EUR", 14),
    "1321.T": ("XTKS", "JPY", 20),
    **{symbol: ("XNYS", "USD", 8) for symbol in SECTORS},
}


def _read(cache, ticker, calendar, currency):
    doc = json.loads((cache / f"{ticker}daily").read_bytes())["chart"]
    if doc["error"] or len(doc["result"]) != 1:
        raise ValueError(f"{ticker}: Yahoo error or ambiguous response")
    data = doc["result"][0]
    meta = data["meta"]
    if (meta["symbol"], meta["currency"]) != (ticker, currency):
        raise ValueError(f"{ticker}: mismatched symbol or currency")
    if meta["exchangeTimezoneName"] != str(calendar.tz) or meta["dataGranularity"] != "1d":
        raise ValueError(f"{ticker}: unexpected timezone or sampling interval")
    local = pd.to_datetime(data["timestamp"], unit="s", utc=True).tz_convert(calendar.tz)
    dates = local.tz_localize(None).normalize().rename("date")
    bars = pd.DataFrame(data["indicators"]["quote"][0], index=dates, dtype=float)
    bars = bars.sort_index().loc[START:END, ["open", "high", "low", "close", "volume"]]
    if not bars.index.is_unique:
        raise ValueError(f"{ticker}: duplicate local dates require manual review")
    return bars


def _validate(bars, sessions, ticker):
    # Reindex before shifting. Holidays and absent quotes are different cases.
    quotes = bars.reindex(sessions)
    present = sessions.isin(bars.index)
    missing = ~np.isfinite(quotes).all(axis=1)
    prices = quotes[["open", "high", "low", "close"]]
    nonpositive = prices.le(0).any(axis=1)
    no_volume = quotes.volume.le(0)
    inconsistent = (
        (quotes.high < quotes[["open", "close"]].max(axis=1))
        | (quotes.low > quotes[["open", "close"]].min(axis=1))
    ) & ~missing & ~nonpositive
    # A missing exit after a genuine opening print cannot be assumed a flat day.
    bad_exit = quotes.open.gt(0) & (~np.isfinite(quotes.close) | quotes.close.le(0))
    if bad_exit.any() or inconsistent.any():
        raise ValueError(f"{ticker}: unresolved exit or impossible price range")
    # No-volume placeholders are unavailable observations, not a liquidity screen.
    valid = ~(missing | nonpositive | no_volume | inconsistent)
    placeholders = no_volume & prices.eq(quotes.open, axis=0).all(axis=1)
    if (quotes.open.gt(0) & ~valid & ~placeholders).any():
        raise ValueError(f"{ticker}: unresolved position after possible opening trade")
    outside = bars.loc[~bars.index.isin(sessions)]
    audit = {
        "sessions": len(sessions),
        "rows_in_range": len(bars),
        "off_calendar": len(outside),
        "off_calendar_positive_volume": int(outside.volume.gt(0).sum()),
        "absent_dates": int((~present).sum()),
        "null_or_nonfinite": int((present & missing).sum()),
        "nonpositive_price": int(nonpositive.sum()),
        "nonpositive_volume": int(no_volume.sum()),
        "invalid_range": int(inconsistent.sum()),
        "usable": int(valid.sum()),
        "unusable": int((~valid).sum()),
        "first_usable": valid[valid].index.min(),
        "unusable_by_year": " ".join(
            f"{year}={count}" for year, count in (~valid).groupby(sessions.year).sum().items()
            if count
        ),
    }
    return quotes.where(valid), audit


def _signals(quotes):
    # The cache begins in January 2009. No D signal on the first observation.
    dates = quotes.index
    return {
        "D": (100 * quotes.close.shift(1) <= 99 * quotes.open.shift(1)),
        "F": pd.Series(~dates.to_period("M").duplicated(), index=dates),
    }


def _simulate(quotes, signal, round_trip_bp):
    # A missing auction proxy remains an unpriced opportunity even when signalled.
    realized = quotes.close / quotes.open - 1
    trade = signal & realized.notna()
    cost = round_trip_bp * 1e-4
    return pd.DataFrame({
        "signal": signal,
        "trade": trade,
        "gross": realized.where(trade, 0.0),
        "net": (realized - cost).where(trade, 0.0),
        "stress": (realized - 2 * cost).where(trade, 0.0),
        "benchmark": (realized - cost).fillna(0.0), "bench_traded": realized.notna(),
    })


def build_daily(cache: Path) -> tuple[dict[tuple[str, str], pd.DataFrame], pd.DataFrame]:
    """Return all sessions in local dates plus one data-quality row per instrument."""
    results, audits = {}, []
    for ticker, (exchange, currency, bp) in MARKETS.items():
        calendar = xcals.get_calendar(exchange, start="2008-12-01", end="2026-01-31")
        sessions = calendar.sessions_in_range(START, END).rename("date")
        bars = _read(cache, ticker, calendar, currency)
        quotes, stats = _validate(bars, sessions, ticker)
        audit = {"ticker": ticker, "exchange": exchange, "currency": currency,
                 "round_trip_bp": bp, **stats}
        for strategy, signal in _signals(quotes).items():
            frame = _simulate(quotes, signal, bp)
            results[ticker, strategy] = frame
            audit[f"{strategy}_unpriced_signals"] = int((signal & ~frame.trade).sum())
        audits.append(audit)
    return results, pd.DataFrame(audits)
