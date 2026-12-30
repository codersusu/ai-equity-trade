"""Offline look-ahead check for the original 16 US holdout rules.

Rerun the *same* signal code on data cut off at each decision, including
dates that produced no orders. Compare with full-history intents and with
the published filled and missed symbols. A.V may decide an exit later:
compare only stops knowable by the cutoff.

This tests the signal layer after normalization. Historical revisions to
vendor data, the universe, prior closes, ex dates, the scheduled FOMC
calendar and each feed's true reporting latency remain outside this check.
For independent raw-input readers see audit_spy, crossaudit and audit_panel.
"""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from copy import copy
from csv import DictReader
from math import isclose
from unittest.mock import patch

import numpy as np
import pandas as pd

import market
import signals
from run import SPLIT
from sources import verify


def check(ok, *message):
    if not ok:
        raise ValueError(message)


def holdout(group, cal):
    start, end = map(pd.Timestamp, SPLIT[group][-1])
    return np.flatnonzero((cal.dates >= start) & (cal.dates <= end))


def published(group, cal, full):
    """Match the full-history intents to both ledgers before truncation."""
    dates = holdout(group, cal)
    by_day = defaultdict(list)
    for rule, orders in full.items():
        for o in orders:
            if dates[0] <= o.day <= dates[-1]:
                check(cal.full[o.day], rule, o, "partial session")
                by_day[rule, o.day].append(o)
    observed = Counter((rule, cal.dates[i].date().isoformat(), order.symbol)
                       for (rule, i), orders in by_day.items() for order in orders)
    target = Counter()
    for name in ("orders", "missed"):
        with (market.OUT / (name + ".csv")).open(encoding="utf-8", newline="") as src:
            target.update((r["rule"], r["date"], r["symbol"]) for r in DictReader(src)
                          if r["rule"].startswith(group + "."))
    check(observed == target, group, "published order list")
    return by_day, target.total()


def comparable(rule, order, minute):
    if rule == "A.V" and order.exit > minute + 1:
        # Future stops may legitimately differ in a truncated history.
        # At the last observation a fixed exit at 15:55 is already known.
        return 385 if minute == 360 else None
    return order.exit


def compare(rule, day, minute, reference, partial):
    previous = [o for o in reference if o.decide <= minute]
    now = [o for o in partial if o.decide <= minute]
    check(len(previous) == len(now), rule, day, minute, "intent count")
    for a, b in zip(previous, now, strict=True):
        check((a.symbol, a.decide, a.entry, a.reference, a.cap) ==
              (b.symbol, b.decide, b.entry, b.reference, b.cap) and
              isclose(a.score, b.score, abs_tol=1e-12, rel_tol=1e-12) and
              comparable(rule, a, minute) == comparable(rule, b, minute),
              rule, day, minute, a, b)


def prefix(book, indices, minute):
    """Copy only prior full sessions plus the current incomplete one."""
    cut = market.Calendar(book.cal.dates[indices], book.cal.full[indices])

    def restrict(values):
        result = values[indices].copy()
        result[-1, minute:] = np.nan
        return result

    bars = {s: market.Bars(*(restrict(getattr(b, col)) for col in market.FIELDS))
            for s, b in book.bars.items()}
    return market.MinuteBook(cut, bars)


def minutes(group):
    is_spy = group == "A"
    cal, bars, _ = market.spy_history() if is_spy else market.stock_history()
    book = market.MinuteBook(cal, bars)
    if is_spy:
        previous, _ = market.prior_and_close("SPY", cal.dates)
        events = pd.read_csv("fomc.csv", parse_dates=["date"]).date
        complete, _ = signals.spy(book)
        windows = {4: ["A.F"], **{n: ["A.V"] for n in range(30, 361, 30)}}
        windows[30].append("A.R")
        windows[360].extend(["A.G", "A.H"])
        history = 14
    else:
        complete = signals.panel(book)
        windows = {15: ["C.X"], 30: ["C.Y"], 360: ["C.Z"]}
        history = 20
    baseline, count = published(group, cal, complete)
    normal = np.flatnonzero(cal.full)
    full_days = holdout(group, cal)
    full_days = full_days[cal.full[full_days]]
    n_checks = 0
    for i in full_days:
        k = normal.searchsorted(i)
        check(k >= history, "not enough prehistory", i)
        indices = normal[k-history:k+1]
        for minute, rules in windows.items():
            cut = prefix(book, indices, minute)
            if is_spy:
                current, _ = signals.spy(cut, previous[indices], events[events <= cal.dates[i]])
            else:
                current = signals.panel(cut)
            for name in rules:
                today = [o for o in current[name] if o.day == history]
                compare(name, cal.dates[i], minute, baseline[name, i], today)
                n_checks += 1
    print(group, len(full_days), "full sessions,", count, "intents,",
          n_checks, "rule-time comparisons matched.", flush=True)


def screens():
    from snapshot_io import build
    cal = market.sessions("2020-02-01", market.LAST)
    # No cached Parquet and no same-day closing prices or future dates in
    # a truncated screen tape. Only the known adjusted prior is supplied.
    book = market.Screens(build(), cal, {})
    complete = signals.screens(book)
    baseline, count = published("B", cal, complete)
    adjusted = {s: market.prior_and_close(s, cal.dates)[0] for s in market.FUNDS}
    full_days = holdout("B", cal)
    full_days = full_days[cal.full[full_days]]
    n_checks = 0
    for i in full_days:
        view = copy(book)
        view.starts = book.starts[[i]]
        view.cal = market.Calendar(cal.dates[[i]], cal.full[[i]])
        view.audit = []
        start = book.starts[i]
        known = {s: a[[i]] for s, a in adjusted.items()}

        def prior(symbol, dates, view=view, known=known):
            check(dates.equals(view.cal.dates), "unexpected request for daily data")
            return known[symbol], None

        for minute in (60, 360):
            view.raw = {}
            for s, (t, p) in book.raw.items():
                lo, hi = t.searchsorted([start, start + 60 * minute], side="left")
                view.raw[s] = t[lo:hi].copy(), p[lo:hi].copy()
            with patch.object(signals, "prior_and_close", prior):
                current = signals.screens(view)
            for name in complete:
                cutoff = 60 if name in {"B.S", "B.L"} else 360
                if minute == cutoff:
                    compare(name, cal.dates[i], minute, baseline[name, i], current[name])
                    n_checks += 1
    print("B", len(full_days), "full sessions,", count, "intents,",
          n_checks, "rule-time comparisons matched.", flush=True)


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--only", choices=["A", "B", "C"], nargs="+", default=["A", "B", "C"])
    groups = cli.parse_args().only
    verify(True, [{"A": "spy", "B": "screens", "C": "panel"}[g] for g in groups])
    for group in groups:
        if group == "B":
            screens()
        else:
            minutes(group)
