"""Independent, intentionally narrow SPY holdout audit. No imports from the engine."""
from collections import deque
from math import floor
from pathlib import Path
from statistics import median, fmean

import exchange_calendars as cal
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
HOLIDAYS = set("20221010 20221111 20231009 20241014 20241111 20251013 20251111".split())


def check():
    chunks = pd.read_csv(ROOT / ".cache/prsdro.csv.gz", chunksize=200000)
    prices = pd.concat(d.loc[d.timestamp.between("2021-11", "2026")] for d in chunks)
    prices.index = pd.to_datetime(prices.pop("timestamp"))
    prices = prices.sort_index().between_time("09:30", "15:59")
    assert prices.index.is_unique
    days = cal.get_calendar("XNYS", start="2021-11-01", end="2025-12-31").schedule
    warmup = days[days.close-days.open == pd.Timedelta("390m")].loc["2021"].tail(20)
    rules = "MBRVN"
    cash = dict.fromkeys(rules, 30000.)
    due = dict.fromkeys(rules, 0.)
    trades = {k: {} for k in rules}
    opening_volumes = deque(maxlen=20)
    moves = deque(maxlen=14)
    for day, session in pd.concat([warmup, days.loc["2022":]]).iterrows():
        if day.strftime("%Y%m%d") not in HOLIDAYS:
            for k in rules:
                cash[k] += due[k]
                due[k] = 0
        if session.close-session.open != pd.Timedelta("390m"):
            continue
        tape = prices.loc[day.strftime("%Y-%m-%d")]
        assert len(tape) == 390 and (tape.volume > 0).all()
        opening = tape.open.iloc[0]
        first, hour = tape.close.iloc[[29, 59]]
        peak = tape.high.iloc[:30].max()
        volume = tape.volume.iloc[:30].sum()
        change = hour/opening - 1
        if day.year >= 2022:
            assert len(opening_volumes) == 20
            signal = dict(M=first > opening, B=hour > peak, R=200*first <= 199*opening,
                          V=hour > peak and 2*volume >= 3*median(opening_volumes),
                          N=change > fmean(moves))
            for k in rules:
                if not signal[k]:
                    continue
                ref, enter, leave = {"M": (359, 361, 385), "R": (29, 31, 150)}.get(k, (59, 61, 385))
                qty = floor(cash[k]*.95/tape.close.iloc[ref])
                if not qty:
                    continue
                entry, exit_ = tape.open.iloc[[enter, leave]]
                assert qty <= 200 and min(entry, exit_)*qty > 101  # $1 min binds
                fees = 1 + qty*3e-6
                paid = qty*entry*1.0001 + fees
                if cash[k] < paid:
                    continue
                cash[k] -= paid
                due[k] += qty*exit_*.9999*(1-20.6e-6) - fees
                trades[k][day] = (qty, 10000*(exit_/entry-1))
        opening_volumes.append(volume)
        moves.append(abs(change))

    table = pd.read_csv(ROOT / "results/holdout.csv").query("ticker == 'SPY'").set_index("rule")
    for k in rules:
        row = table.loc[k]
        path = ROOT / f".cache/ledgers/SPY_{k}_holdout.csv"
        ledger = pd.read_csv(path, parse_dates=["date"], index_col="date")
        qty = pd.Series({d: item[0] for d, item in trades[k].items()})
        np.testing.assert_array_equal(qty.reindex(ledger.index, fill_value=0), ledger.qty)
        assert len(trades[k]) == row.trades
        gross = fmean(item[1] for item in trades[k].values())
        net = (cash[k]+due[k])/300 - 100
        np.testing.assert_allclose([gross, net], [row.gross_bp, row.total_pct], rtol=0, atol=1e-7)
        print(k, len(trades[k]), "trades: daily quantities, gross bp and net return confirmed")


if __name__ == "__main__":
    check()
