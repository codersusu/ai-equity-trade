"""Reconstruct B.S from the original CSVs, without pandas or the backtester.

Run from intraday-lab after verifying the source snapshot. Uses only Python's
standard library. Floating point is used only to compare against published
rounded outputs. Short-session and bank settlement dates are enumerated.
"""
from collections import defaultdict
import csv
import re
from datetime import datetime
from decimal import Decimal as D, ROUND_CEILING
from math import isclose, prod
from pathlib import Path
import zipfile

TICKERS = ["SPY", "QQQ", "IWM"]
SHORT = set("2024-07-03 2024-11-29 2024-12-24 2025-07-03 2025-11-28 2025-12-24 2026-11-27 2026-12-24".split())
NON_SETTLING = set("2024-10-14 2024-11-11 2025-10-13 2025-11-11 2026-10-12 2026-11-11".split())
WINDOWS = re.compile(rb" (?:0?9:30|10:29|10:30|15:55):")


def require(ok, *message):
    if not ok:
        raise ValueError(message)


def recording():
    # Keep only the four one-minute slices required. Deduplicate after
    # reading ALL versions of a time key. No normalized parquet is used.
    records = defaultdict(set)
    with zipfile.ZipFile(".cache/raw/tos.zip") as archive:
        for info in archive.infolist():
            if "week ending" not in info.filename or info.filename.split("ending ")[1][:4] < "2024":
                continue
            with archive.open(info) as raw:
                header = raw.readline()
                delim = b"\t" if b"\t" in header else b","
                if b"TimeStamp" in header:
                    require(header.split(delim)[5:8] == [s.encode() for s in TICKERS], info.filename)
                else:
                    raw.seek(0)
                for line in raw:
                    # The time literal may include an explicit .000 suffix.
                    if not WINDOWS.search(line, 0, 38):
                        continue
                    fields = line.split(delim, 8)
                    stamp = fields[1].decode()
                    t = (datetime.strptime(stamp, "%m/%d/%Y %H:%M:%S") if "/" in stamp
                         else datetime.fromisoformat(stamp))
                    require(t.microsecond == 0, stamp)
                    def number(x):
                        try:
                            return D(x.decode())
                        except ArithmeticError:
                            return None
                    records[t].add(tuple(number(s) for s in fields[5:8]))
    raw_day = defaultdict(lambda: {s: defaultdict(list) for s in TICKERS})
    for t in sorted(records):
        if len(records[t]) != 1:
            continue
        prices = next(iter(records[t]))
        for s, p in zip(TICKERS, prices):
            if p is not None and p.is_finite() and p>0:
                raw_day[t.date().isoformat()][s][t.strftime("%H:%M")].append((t.second, p))
    return raw_day


def observe(bucket):
    if not bucket or bucket[-1][0]<48 or len({p for _, p in bucket})<2:
        return None
    return bucket[-1][1]


def signal(day):
    returns = {}
    for symbol in sorted(TICKERS):
        p = observe(day[symbol]["09:30"])
        q = observe(day[symbol]["10:29"])
        if p is None or q is None or q<=p:
            return None
        returns[symbol] = q/p
    winner = max(returns, key=returns.get)
    return winner, observe(day[winner]["10:29"])


def charge(amount):
    return amount.quantize(D(".01"), rounding=ROUND_CEILING)


def side(amount, q, sell):
    commission = charge(min(amount / 100, max(D(1), D(".005")*q)))
    charge_cat = charge(q*D(".000003"))
    if sell:
        return amount-commission-charge_cat-charge(amount*D(".0000206"))-charge(min(
            D("9.79"), q*D(".000195")))
    return amount+commission+charge_cat


def rows(name):
    with Path("results", name+".csv").open(encoding="utf-8") as file:
        return {r["date"]: r for r in csv.DictReader(file) if r["rule"]=="B.S"}


def audit():
    daily, fills = rows("daily"), rows("orders")
    require(len(daily)==747 and max(daily)=="2026-12-22", "session coverage")
    raw = recording()
    capital = available = D(30000)
    receivable = D(0)
    count = 0
    for date, published in sorted(daily.items()):
        if date not in NON_SETTLING:
            available += receivable
            receivable = D(0)
        choice = signal(raw[date]) if date not in SHORT else None
        require(int(published["orders"])==bool(choice), date, "signal")
        if not choice:
            require(date not in fills and float(published["ret"])==0, date, "inactive")
            continue
        name, prior = choice
        q = int(available * D(".9") / prior)
        entry = next((v for v in raw[date][name]["10:30"] if 15 <= v[0] <= 27), None)
        exit_ = next((v for v in raw[date][name]["15:55"] if v[0] >= 15), None)
        require(entry and exit_ and date in fills, date, name, "missing fill")
        order = fills.pop(date)
        require((name, q, entry[0]+3600, exit_[0]+23100) ==
                (order["symbol"], int(order["qty"]), int(order["entry_sec"]),
                 int(order["exit_sec"])), date, name, q, entry[0], exit_[0])
        debit = side(q * entry[1] * D("1.0001"), q, False)
        credit = side(q * exit_[1] * D(".9999"), q, True)
        require(0 < debit <= available, date, "funding")
        pnl = credit-debit
        observed = [float(published["ret"]), float(order["gross_bp"]), float(order["net_bp"])]
        expected = [pnl/capital, (exit_[1]/entry[1]-1)*10000, 10000*pnl/(q*entry[1])]
        for a,b in zip(observed, expected):
            require(isclose(a, float(b), abs_tol=1e-10, rel_tol=1e-10), date, a, b)
        available -= debit
        receivable += credit
        capital += pnl
        require(capital==available+receivable, date, "balance")
        count += 1
    require(not fills and count==222, count, "unreconciled fills")
    terminal = 30000*prod(1+float(v["ret"]) for v in daily.values())
    require(abs(terminal-float(capital))<1e-6, terminal, capital)
    print("B.S raw CSV check:", len(daily), "sessions,", count,
          "round trips, all decisions, shares, seconds and costs match.")
    print("Terminal equity USD", round(capital, 6))


if __name__ == "__main__":
    audit()
