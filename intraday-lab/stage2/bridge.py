"""Bridge the original feeds and today's monthly archive on common dates.

Each side of the comparison uses its own original signal and sizing logic.
The price-swap column instead holds the monthly archive orders and shares
fixed, then samples the older feed at the SAME planned minute. Independent
data files may still share underlying trades. No additional candidate.
"""
import argparse
from contextlib import chdir
from pathlib import Path

import numpy as np
import pandas as pd

from inputs import CACHE, PARENT
from ledger import CAL, WINDOWS, PrintPair, ETF_CLASS, costs, replay, slots_for
from panels import read_panel
from scoring import OUT, publish
import account
import cycle
import market
import signals
import snapshot_io
import sources
from stats import compounds


def old_signal_days(book, orders, start, end):
    return {(book.cal.dates[p.day], p.symbol) for p in orders if start <= book.cal.dates[p.day] <= end}


def same_clock(book, r):
    day = book.cal.dates.get_loc(r.date)
    s = r.symbol
    if isinstance(book, market.Screens):
        t, value = book.raw[s]
        starts = book.starts[day]+60*np.array([r.entry_min, r.exit_plan])
        offsets = np.searchsorted(t, starts)
        if offsets[-1] >= len(t) or np.any(t[offsets]-starts > 12):
            return None
        a, b = value[offsets]
    else:
        px = book.bars[s].open[day]
        a, b = px[r.entry_min], px[r.exit_plan]
    if not np.isfinite(a+b) or r.exit_plan != r.exit_min:
        return None
    return PrintPair(a, np.nan, b, np.nan, r.exit_plan)


def evaluate(name, old_name, start, book, legacy, main):
    start, end = pd.Timestamp(start), pd.Timestamp(WINDOWS["test"][1])
    slots = slots_for(name)
    old = account.replay(book, legacy, start, end, slots=slots, stock=slots == 3)
    current = [o for o in main[name] if start <= CAL.dates[o.plan.day] <= end]
    new = replay(current, slots, "test")
    before = old_signal_days(book, legacy, start, end)
    now = {(CAL.dates[o.plan.day], o.plan.symbol) for o in current}
    a, b = ({d for d, sym in side} for side in (before, now))
    hit = []
    for r in new.trades.itertuples():
        pair = same_clock(book, r)
        if pair is None:
            continue
        category = ETF_CLASS.get(r.symbol, "stock")
        debit, credit, _ = costs(r.qty, pair, "base", category)
        hit.append((r.pnl, credit-debit, (pair.sell/pair.buy-1)*1e4-r.gross_bp))
    paired = pd.DataFrame(hit, columns=["same_size_base_usd", "swap_usd", "gross_delta_bp"])
    delta = paired.gross_delta_bp.abs()
    matched_days = len(a & b)
    overlap = len(before & now)
    assert (old.daily.index == new.daily.loc[start:end].index).all()
    return dict(rule=name, reference=old_name, start=start, end=end, days=len(old.daily),
        old_signals=len(before), new_signals=len(now), common_signals=overlap,
        same_symbol_jaccard_pct=100*overlap/len(before | now), old_signal_days=len(a),
        new_signal_days=len(b), common_days=matched_days, old_trades=len(old.trades),
        new_trades=len(new.trades), old_total_pct=100*compounds(old.daily.ret.to_numpy()),
        new_total_pct=100*compounds(new.daily.ret.to_numpy()), exact_clock_pairs=len(paired),
        same_size_base_usd=paired.same_size_base_usd.sum(), swap_usd=paired.swap_usd.sum(),
        median_abs_gap_bp=delta.median(), p95_abs_gap_bp=delta.quantile(.95),
        mean_gap_bp=paired.gross_delta_bp.mean())


def development(root):
    """2015-19 from the same raw archives, reduced by separate code."""
    old = PARENT/"results"/"transfer"
    before = pd.read_csv(old/"daily.csv", parse_dates=["date"])
    calendar = pd.read_csv(old/"cycle_daily.csv", parse_dates=["date"])
    new = pd.read_csv(root/"validate"/"develop"/"daily.csv.gz", index_col="date", parse_dates=True)
    rows = []
    for source, name in [("T.S", "B.3"), ("T.X", "X.sp"), ("QQQ", "M.QQQ")]:
        prior = (before[before.rule == source] if source.startswith("T.") else
                 calendar[calendar.source == source]).set_index("date").ret
        here = new[name+"/base"]
        assert prior.index.equals(here.index)
        diff = (here-prior).abs()*1e4
        rows.append(dict(rule=name, reference=source, days=len(diff), above_001_bp=int((diff > .01).sum()),
            max_abs_bp=diff.max(), old_pct=100*compounds(prior), new_pct=100*compounds(here)))
    return pd.DataFrame(rows)


def run(root=OUT, download=False):
    out = root/"test"
    publish(development(root), out/"prior_reduction.csv")
    main = read_panel(CACHE/"runs"/"test"/"primary.parquet")
    rows = []
    start = WINDOWS["test"][0]
    with chdir(PARENT):
        sources.verify(not download, ["spy", "screens", "panel"])
        cal, bars, _ = market.spy_history()
        book = market.MinuteBook(cal, bars)
        legacy, _ = signals.spy(book)
        for k, v in [("V.SPY", "A.V"), ("F.SPY", "A.F")]:
            rows.append(evaluate(k, v, start, book, legacy[v], main))
        del cal, bars, book, legacy
        cal = market.sessions("2020-02-01", sources.LAST)
        close = {s: market.prior_and_close(s, cal.dates)[1] for s in market.FUNDS}
        book = market.Screens(snapshot_io.build(), cal, close)
        legacy = signals.screens(book)["B.S"]
        rows.append(evaluate("B.3", "B.S", start, book, legacy, main))
        turn = cycle.turn(cal.dates)
        legacy = [o for o in cycle.orders(book, "B", "QQQ") if turn[o.day]]
        rows.append(evaluate("M.QQQ", "M.B.QQQ", start, book, legacy, main))
        del cal, book, legacy
        cal, bars, _ = market.stock_history()
        book = market.MinuteBook(cal, bars)
        legacy = signals.panel(book)["C.X"]
        for date in ["2025-05-01", "2026-01-01"]:
            rows.append(evaluate("X.65", "C.X", date, book, legacy, main))
    q1 = rows[-1]
    ref = pd.read_csv(PARENT/"results"/"overlap"/"summary.csv")
    same = ref[ref.signal == ref.fill].set_index("signal")
    for k, v in [("old", "C"), ("new", "M")]:
        assert q1[k+"_trades"] == same.loc[v, "trades"]
        np.testing.assert_allclose(q1[k+"_total_pct"], same.loc[v, "total_pct"], atol=1e-8)
    publish(pd.DataFrame(rows), out/"other_sources.csv")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    cli.add_argument("--download", action="store_true")
    run(**vars(cli.parse_args()))
