"""Intraday hypotheses and fills. Time offsets in minutes from 09:30 New York."""
from pathlib import Path
import numpy as np
import pandas as pd
import exchange_calendars as xc

FIELDS = ["open", "high", "low", "close", "volume"]
RULES = ("M", "B", "R", "V", "N")
SECTOR = {
    "technology": "AAPL ADBE AMD AVGO INTU MSFT NVDA QCOM TXN",
    "communications": "CHTR CMCSA GOOGL META NFLX",
    "discretionary": "AMZN BKNG MELI SBUX TSLA",
    "staples": "COST PEP",
    "health": "AMGN GILD MRNA",
}
GROUP = {s: k for k, members in SECTOR.items() for s in members.split()}


def universes(cache: Path):
    # Filter by date strings before parsing the multi-million row file.
    df = pd.read_csv(cache / "prsdro.csv.gz")
    yield "SPY", 1, "2009-01-01", "2026-03-31", df
    del df
    df = pd.read_parquet(cache / "qqq.parquet").rename(columns=str.lower)
    yield "QQQ", 1, "2014-01-01", "2023-12-31", df
    del df
    stocks = pd.read_parquet(cache / "deer5.parquet").rename(columns={"date": "timestamp"})
    assert set(stocks.symbol) - {"GOOG", "ES"} == set(GROUP)
    for symbol in sorted(GROUP):
        yield symbol, 5, "2022-08-01", "2024-09-30", stocks[stocks.symbol == symbol]


def schedule(start, end):
    return xc.get_calendar("XNYS", start="2008-01-01", end="2027-01-01").schedule.loc[start:end]


def prepare(symbol, step, start, end, raw):
    """Produce a scheduled grid, not a retrospectively selected sample of 'good' days."""
    cal = schedule(start, end)
    full = cal.index[cal.close - cal.open == pd.Timedelta(minutes=390)]
    df = raw.loc[(raw.timestamp >= start) & (raw.timestamp < str(pd.Timestamp(end) +
                  pd.Timedelta(days=1))[:10]), ["timestamp", *FIELDS]].copy()
    df["timestamp"] = pd.to_datetime(df.timestamp)
    df = df.set_index("timestamp").between_time("09:30", "15:59").sort_index()
    n = len(df)
    df = df.reset_index().drop_duplicates().set_index("timestamp")
    same = n - len(df)
    if df.index.has_duplicates:
        raise ValueError(f"{symbol} conflicting duplicate timestamps")
    dates = df.index.normalize()
    mins = (df.index - dates) / pd.Timedelta(minutes=1) - 570
    grid = (mins % step == 0) & dates.isin(full)
    valid = (np.isfinite(df).all(axis=1) & (df > 0).all(axis=1)
             & (df.high >= df[["open", "close", "low"]].max(axis=1))
             & (df.low <= df[["open", "close", "high"]].min(axis=1)))
    # Never infer the availability of an opening trade from subsequent price moves.
    # Placeholders with zero volume and all prices equal are treated as no print.
    execution_times = [31, 35, 61, 65, 150, 152, 361, 365, 385, 387]
    empty = (df.volume == 0) & (df.open == df.close) & (df.high == df.low) & (df.high == df.open)
    suspect = grid & mins.isin(execution_times) & ~valid & ~empty & df.open.gt(0)
    if suspect.any() and symbol != "AMGN":
        raise ValueError(f"{symbol} invalid execution print requires review")
    tidy = df.loc[valid & grid].copy()
    tidy.index = pd.MultiIndex.from_arrays([dates[valid & grid], mins[valid & grid].astype(int)])
    wide = tidy.unstack().reindex(index=full, columns=pd.MultiIndex.from_product(
        [FIELDS, range(0, 390, step)]))
    bars = {k: wide[k] for k in FIELDS}
    misses = bars["open"].isna().sum(axis=1)
    audit = dict(ticker=symbol, interval=step, sessions=len(cal), full=len(full),
                 regular_rows_before_calendar=n, exact_duplicates=same,
                 off_grid=int((mins % step != 0).sum()), invalid_on_grid=int((~valid & grid).sum()),
                 unexpected_session=int((~dates.isin(cal.index)).sum()),
                 short_or_closed=int((~dates.isin(full)).sum()),
                 entirely_missing=int((misses == 390 // step).sum()),
                 incomplete_incl_missing=int((misses > 0).sum()), missing_bars=int(misses.sum()))
    return cal.index, bars, audit, misses[misses > 0]


def signals(bars, step):
    o, c, h, v = (bars[f] for f in ("open", "close", "high", "volume"))
    a = c[30-step] / o[0] - 1
    b = c[60-step] / o[0] - 1
    peak = h.loc[:, :30-step].max(axis=1, skipna=False)
    volume = v.loc[:, :30-step].sum(axis=1, skipna=False)
    typical = volume.shift().rolling(20).median()
    noise = b.abs().shift().rolling(14).mean()
    breakout = c[60-step] > peak
    return {"M": a > 0, "B": breakout, "R": 200*c[30-step] <= 199*o[0],
            "V": breakout & (volume >= 1.5 * typical), "N": b > noise}


def window(bars, rule, step, late=False):
    """Route at the signal boundary or later. Size from the last known close."""
    start = {"M": 360, "R": 30}.get(rule, 60)
    enter = start + (5 if late else step)
    exit_at = (150 if rule == "R" else 385) + (2 if late else 0)
    o, v = bars["open"], bars["volume"]
    tail = o.loc[:, exit_at:]
    # A missing scheduled exit is never silently replaced with a past print.
    actual = tail.notna().idxmax(axis=1)
    price = tail.bfill(axis=1).iloc[:, 0]
    vol = v.loc[:, exit_at:].bfill(axis=1).iloc[:, 0]
    return pd.DataFrame(dict(ref=bars["close"][start-step], buy=o[enter], sell=price,
                             buyvol=v[enter], sellvol=vol, delay=actual - exit_at))


def validate_exit(win, active):
    bad = active & win.ref.notna() & win.buy.notna() & win.sell.isna()
    if bad.any():
        raise ValueError(f"Unresolved exit, review required {win.index[bad].tolist()}")


def fixed(win, active, sessions, bps):
    """Notional diagnostic for prices with unclear adjustment history."""
    valid = win.ref.notna() & win.buy.notna()
    validate_exit(win, pd.Series(True, index=win.index))
    use = active & valid
    move = win.sell / win.buy - 1
    return pd.DataFrame({
        "signal": active, "trade": use, "gross": move.where(use, 0),
        "net": (move - bps/1e4).where(use, 0),
        "stress": (move - 2*bps/1e4).where(use, 0),
        "benchmark": (move - bps/1e4).where(valid, 0), "bench_traded": valid,
        "delayed_exit": (win.delay > 0) & use,
    }).reindex(sessions, fill_value=0).astype({"signal": bool, "trade": bool})


def commission(q, value):
    return min(.01 * value, max(1., .005 * q))


def transact(q, buy, sell, friction, fee):
    """Friction is half-spread plus slippage per side in bp. No rounding of fees."""
    paid = q * buy * (1 + friction/1e4)
    received = q * sell * (1 - friction/1e4)
    if fee == "zero":
        return paid, received
    if fee == "fixed":
        paid += commission(q, paid)
        received -= commission(q, received)
    elif fee != "free":
        raise ValueError(fee)
    return paid + .000003*q, received - .000003*q - .0000206*q*sell*(1-friction/1e4)


def lag(date):
    if date < pd.Timestamp("2017-09-05"):
        return 3
    return 2 if date < pd.Timestamp("2024-05-28") else 1


def settlement_indices(sessions, historic):
    """Approximate US cash availability. Exclude two recurring bank-only holidays."""
    oct_mon = ((sessions.month == 10) & (sessions.weekday == 0) &
               (sessions.day >= 8) & (sessions.day <= 14))
    veterans = (sessions.month == 11) & ((sessions.day == 11) |
               ((sessions.day == 12) & (sessions.weekday == 0)))
    clearing = np.flatnonzero(~(oct_mon | veterans))
    lags = np.array([lag(d) for d in sessions]) if historic else 1
    pos = np.searchsorted(clearing, np.arange(len(sessions)), side="right") + lags - 1
    return np.r_[clearing, len(sessions)][np.minimum(pos, len(clearing))]


def account(win, active, sessions, capital=30000., friction=1., fee="fixed", historic=False):
    """Mark to cash each day. Earlier sales remain receivables until settlement."""
    validate_exit(win, active)
    w = win.reindex(sessions)
    enabled = active.reindex(sessions, fill_value=False).to_numpy()
    values = np.zeros((len(w), 8))
    equity, pending = capital, []
    settle = settlement_indices(sessions, historic)
    for i, row in enumerate(w.itertuples()):
        if not enabled[i] or not (row.buy > 0 and row.ref > 0):
            continue
        pending = [(d, v) for d, v in pending if d > i]
        available = equity - sum(v for _, v in pending)
        qty = int(.95 * available / row.ref)
        if qty < 1:
            continue
        paid, received = transact(qty, row.buy, row.sell, friction, fee)
        if paid > available:
            continue  # order rejected by the cash limit
        pnl = received - paid
        gross = qty * (row.sell - row.buy)
        values[i] = (qty, gross/equity, pnl/equity, gross/(qty*row.buy)*1e4,
                     pnl/(qty*row.buy)*1e4, qty/row.buyvol, qty/row.sellvol, row.delay)
        pending.append((settle[i], received))
        equity += pnl
        if equity <= 0:
            raise ValueError("account exhausted")
    out = pd.DataFrame(values, index=sessions, columns=[
        "qty", "gross", "net", "gross_bp", "net_bp", "entry_share", "exit_share", "exit_delay"])
    out["signal"] = enabled
    out["trade"] = out.qty > 0
    return out


def scenarios(win, later, active, sessions):
    base = account(win, active, sessions)
    bench = account(win, pd.Series(True, index=win.index), sessions)
    base["benchmark"] = bench.net
    base["bench_traded"] = bench.trade
    for name, args in {
        "zero": dict(friction=0., fee="zero"), "free": dict(fee="free"),
        "stress": dict(friction=3.), "small": dict(capital=10000.), "historic": dict(historic=True)
    }.items():
        base[name] = account(win, active, sessions, **args).net
    base["late"] = account(later, active, sessions).net
    rng = np.random.default_rng(20261230)
    # Omit exactly ceil(10%) of actual trades and replay from the same opening capital.
    k = int(np.ceil(base.trade.sum() / 10))
    for label, days in [("miss", rng.choice(base.index[base.trade], k, replace=False)),
                        ("adverse", base.loc[base.trade, "net_bp"].nlargest(k).index)]:
        base[label] = account(win, active & ~active.index.isin(days), sessions).net
    return base
