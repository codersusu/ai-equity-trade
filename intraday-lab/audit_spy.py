"""Reconstruct the five A paths from the original SPY minute file.

Uses the Python standard library and helpers from the independent Decimal
ledger. Run with 'python -S audit_spy.py'. The historical calendar is
enumerated, prices arrive in reverse order in parts of the source, and
the volatility and price-volume tests are evaluated forward one day at a
time. This file imports none of the research engine or data converters.
"""
from collections import defaultdict, deque
import csv
from datetime import date, timedelta
from decimal import Decimal as D
import gzip
from math import isclose

from crossaudit import (CLOSED, SHORT, NON_SETTLING, anchors, require, rows, side)

CLOSURES = CLOSED | set("""
2019-12-25
2020-01-01 2020-01-20 2020-02-17 2020-04-10 2020-05-25 2020-07-03 2020-09-07 2020-11-26 2020-12-25
2021-01-01 2021-01-18 2021-02-15 2021-04-02 2021-05-31 2021-07-05 2021-09-06 2021-11-25 2021-12-24
2022-01-17 2022-02-21 2022-04-15 2022-05-30 2022-06-20 2022-07-04 2022-09-05 2022-11-24 2022-12-26
2023-01-02 2023-01-16 2023-02-20 2023-04-07 2023-05-29 2023-06-19 2023-07-04 2023-09-04 2023-11-23 2023-12-25
""".split())
PARTIAL = SHORT | set("""
2019-12-24 2020-11-27 2020-12-24 2021-11-26 2022-11-25 2023-07-03 2023-11-24
""".split())
BANK = NON_SETTLING | set("""
2020-10-12 2020-11-11 2021-10-11 2021-11-11 2022-10-10 2022-11-11 2023-10-09
""".split())


def sessions():
    x = date(2019, 12, 1)
    while x <= date(2026, 3, 31):
        if x.weekday() < 5 and x.isoformat() not in CLOSURES:
            yield x.isoformat()
        x += timedelta(days=1)


def raw(days):
    tape = {t: {} for t in days if t not in PARTIAL}
    with gzip.open(".cache/raw/spy.csv.gz", "rt", encoding="utf-8") as file:
        reader = csv.reader(file)
        require(next(reader) == "timestamp open high low close volume".split(), "SPY columns")
        for timestamp, *fields in reader:
            d = timestamp[:10]
            if d not in tape:
                continue
            k = 60 * int(timestamp[11:13]) + int(timestamp[14:16]) - 570
            if not 0 <= k < 390:
                continue
            o, hi, lo, c, volume = values = tuple(map(D, fields))
            require(timestamp[16:] == ":00" and lo > 0 and lo <= o <= hi
                    and lo <= c <= hi and volume > 0, timestamp, "bad record")
            if k in tape[d]:
                require(tape[d][k] == values, timestamp, "conflict")
            tape[d][k] = values
    return tape


def instructions(tape, prev, announcements):
    schedules = {"A."+k: {} for k in "FGHRV"}
    history = defaultdict(lambda: deque(maxlen=14))
    for day, bars in sorted(tape.items()):
        prior = prev[day]
        if day in announcements and 3 in bars:
            schedules["A.F"][day] = (5, 260)
        if 359 in bars:
            for tag, idx in [("A.G", 29), ("A.H", 359)]:
                if idx in bars and bars[idx][3] > prior:
                    schedules[tag][day] = (361, 385)
        if (0 in bars and 29 in bars and bars[0][0] <= D(".99") * prior
                and bars[29][3] > bars[0][0]):
            schedules["A.R"][day] = (31, 385)
        # Compute accumulated typical-price numerator and volume online.
        money = shares = D(0)
        uninterrupted = True
        first = exit_ = None
        for k in range(390):
            if k in bars:
                _, high, low, c, v = bars[k]
                shares += v
                money += v * (high + low + c)
            else:
                uninterrupted = False
            if (k+1) % 30 or k >= 360:
                continue
            window = history[k]
            valid = len(window) == 14 and None not in window
            strong = False
            move = None
            if k in bars and 0 in bars:
                start, observed = bars[0][0], bars[k][3]
                move = abs(observed / start - 1)
                if valid and uninterrupted:
                    strong = (observed > max(start, prior) * (1 + sum(window)/14)
                              and observed * 3 * shares > money)
            window.append(move)
            if first is None and strong:
                first = k+2
            elif first is not None and exit_ is None and not strong:
                exit_ = k+2
        if first:
            schedules["A.V"][day] = (first, exit_ or 385)
    return schedules


def audit(rule, days, tape, plans):
    dailies, orders = rows("daily", rule), rows("orders", rule)
    require(set(dailies) == set(days) and len(dailies) == 1569, rule, "calendar")
    equity = cash = D(30000)
    pending = D(0)
    count = 0
    for d in days:
        if d not in BANK:
            cash += pending
            pending = D(0)
        today = dailies[d]
        require(int(today["orders"]) == int(today["fills"]) == int(d in plans), rule, d)
        if d not in plans:
            require(float(today["ret"]) == 0 and d not in orders, rule, d, "unexpected")
            continue
        ev = orders.pop(d)
        buy, sale = plans[d]
        minute = tape[d]
        qty = int(cash * D(".9") / minute[buy-2][3])
        sale = next(i for i in range(sale, 390) if i in minute)
        require((qty, buy-1, buy*60, sale*60) ==
                tuple(int(ev[k]) for k in ("qty","decision_min","entry_sec","exit_sec")), rule,d,ev)
        start, end = minute[buy][0], minute[sale][0]
        debit = side(start * qty * D("1.0001"), qty, False)
        credit = side(end * qty * D(".9999"), qty, True)
        require(0 < debit <= cash, rule, d, "budget")
        profit = credit - debit
        for key, amount in [("ret", profit / equity), ("gross_bp", 10000 * (end/start-1)),
                            ("net_bp", 10000 * profit / (qty*start)), ("contribution", profit/equity)]:
            published = float((today if key == "ret" else ev)[key])
            require(isclose(published, float(amount), rel_tol=1e-10, abs_tol=1e-10),
                    rule, d, key, amount, published)
        cash -= debit
        pending += credit
        equity += profit
        require(equity == cash + pending, rule, d, "balance")
        count += 1
    require(not orders, rule, "unreconciled fills")
    print(rule, len(days), "sessions and", count, "round trips match from raw data. Final USD",
          round(equity, 6))


if __name__ == "__main__":
    with open("fomc.csv", encoding="utf-8") as file:
        events = {x["date"] for x in csv.DictReader(file)}
    timeline = list(sessions())
    tape = raw(timeline)
    plans = instructions(tape, anchors("SPY"), events)
    for rule in sorted(plans):
        audit(rule, [d for d in timeline if d >= "2020"], tape, plans[rule])
