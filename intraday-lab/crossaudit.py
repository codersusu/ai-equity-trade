"""Independent Decimal reconstruction of the retail ETF paths from raw CSVs.

Run from intraday-lab after verifying the source snapshot. Uses only Python's
standard library. Floating point is used only to compare against published
rounded outputs. Short-session and bank settlement dates are enumerated.
"""
from collections import defaultdict
import csv
import re
import json
from zoneinfo import ZoneInfo
from datetime import date as Date, datetime, timedelta
from decimal import Decimal as D, ROUND_CEILING
from math import isclose, prod
from pathlib import Path
import zipfile

TICKERS = ["SPY", "QQQ", "IWM"]
SHORT = set("2024-07-03 2024-11-29 2024-12-24 2025-07-03 2025-11-28 2025-12-24 2026-11-27 2026-12-24".split())
NON_SETTLING = set("2024-10-14 2024-11-11 2025-10-13 2025-11-11 2026-10-12 2026-11-11".split())
WINDOWS = re.compile(rb" (?:0?9:3[045]|0?9:59|10:29|10:30|12:00|15:29|15:30|15:55):")


def require(ok, *message):
    if not ok:
        raise ValueError(message)


def recording():
    # Keep only the one-minute slices required. Deduplicate after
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
        for s, p in zip(TICKERS, prices, strict=True):
            if p is not None and p.is_finite() and p>0:
                raw_day[t.date().isoformat()][s][t.strftime("%H:%M")].append((t.second, p))
    return raw_day


def observe(bucket):
    if not bucket or bucket[-1][0]<48 or len({p for _, p in bucket})<2:
        return None
    return bucket[-1][1]


def anchors(symbol):
    """Previous unadjusted daily close less the current cash distribution."""
    data = json.loads(Path(f".cache/raw/{symbol}_1d.json").read_bytes())["chart"]["result"][0]
    zone = ZoneInfo("America/New_York")
    def key(t):
        return datetime.fromtimestamp(t, zone).date().isoformat()
    dividends = defaultdict(D)
    for record in data["events"]["dividends"].values():
        dividends[key(record["date"])] += D(str(record["amount"]))
    dates = [key(v) for v in data["timestamp"]]
    require(len(set(dates)) == len(dates), symbol, "daily duplicates")
    require(not any("2019-12-01" <= key(split["date"]) <= "2026-12-22"
                    for split in data["events"].get("splits", {}).values()), symbol, "split")
    closes = data["indicators"]["quote"][0]["close"]
    return {d: D(str(round(closes[i-1], 8))) - dividends[d]
            for i, d in enumerate(dates) if i and d >= "2019-12-01" and closes[i-1]}


def signal(day, rule, date, prev):
    if rule.startswith(("B.G.", "B.H.")):
        symbol = rule.split(".")[-1]
        price = observe(day[symbol]["15:29"])
        trigger = observe(day[symbol]["09:59"]) if rule[2] == "G" else price
        if trigger and price and trigger > prev[symbol][date]:
            return symbol, price
        return None
    returns = {}
    for symbol in sorted(TICKERS):
        p = observe(day[symbol]["09:30"])
        q = observe(day[symbol]["10:29"])
        if p is None or q is None:
            return None
        returns[symbol] = q/p
    if rule == "B.S" and min(returns.values()) > 1:
        picked = max(returns, key=returns.get)
    elif (rule == "B.L" and sum(v > 1 for v in returns.values()) == 2
          and min(returns.values()) < 1):
        picked = min(returns, key=returns.get)
    else:
        return None
    return picked, observe(day[picked]["10:29"])


def charge(amount):
    return amount.quantize(D(".01"), rounding=ROUND_CEILING)


def side(amount, q, sell):
    commission = charge(min(amount / 100, max(D(1), D(".005")*q)))
    charge_cat = charge(q*D(".000003"))
    if sell:
        return amount-commission-charge_cat-charge(amount*D(".0000206"))-charge(min(
            D("9.79"), q*D(".000195")))
    return amount+commission+charge_cat


CLOSED=set(("""
2024-01-01 2024-01-15 2024-02-19 2024-03-29 2024-05-27 2024-06-19 2024-07-04 2024-09-02 2024-11-28 2024-12-25
2025-01-01 2025-01-09 2025-01-20 2025-02-17 2025-04-18 2025-05-26 2025-06-19 2025-07-04 2025-09-01 2025-11-27 2025-12-25
2026-01-01 2026-01-19 2026-02-16 2026-04-03 2026-05-25 2026-06-19 2026-07-03 2026-09-07 2026-11-26 2026-12-25
""").split())


def calendar():
    months=defaultdict(list)
    d=Date(2024,1,1)
    while d<=Date(2026,12,31):
        if d.weekday()<5 and d.isoformat() not in CLOSED:
            months[d.strftime("%Y-%m")].append(d.isoformat())
        d+=timedelta(days=1)
    all_days={t for g in months.values() for t in g if t<="2026-12-22"}
    turns={t for g in months.values() for t in (g[:3]+g[-1:])}
    return all_days,turns


def rows(name,rule):
    root=Path("results/cycle") if rule.startswith("M.") else Path("results")
    with (root/(name+".csv")).open(encoding="utf-8") as file:
        return {r["date"]: r for r in csv.DictReader(file) if r["rule"]==rule}


def reconstruct(raw,rule,prev=None):
    daily, fills = rows("daily",rule), rows("orders",rule)
    days,turns=calendar()
    require(len(daily)==747 and set(daily)==days,rule,"session coverage")
    setting=rule=="M.B.QQQ"
    entry_minute,entry_start=("09:35",300) if setting else ("10:30",3600)
    if rule.startswith(("B.G.", "B.H.")):
        entry_minute,entry_start="15:30",21600
    exit_minute,exit_start=("12:00",9000) if rule=="B.L" else ("15:55",23100)
    capital = available = D(30000)
    receivable = D(0)
    count = 0
    for date, published in sorted(daily.items()):
        if date not in NON_SETTLING:
            available += receivable
            receivable = D(0)
        if setting:
            require(int(published["scheduled"])==(date in turns),rule,date,"monthly date")
            value=observe(raw[date]["QQQ"]["09:34"])
            choice=("QQQ",value) if date in turns and date not in SHORT and value else None
        else:
            choice=signal(raw[date], rule, date, prev) if date not in SHORT else None
        require(int(published["orders"])==bool(choice), date, "signal")
        if not choice:
            require(date not in fills and float(published["ret"])==0, date, "inactive")
            continue
        name, prior = choice
        q = int(available * D(".9") / prior)
        entry = next((v for v in raw[date][name][entry_minute] if 15 <= v[0] <= 27), None)
        exit_ = next((v for v in raw[date][name][exit_minute] if v[0] >= 15), None)
        require(entry and exit_ and date in fills, date, name, "missing fill")
        order = fills.pop(date)
        require((name, q, entry[0]+entry_start, exit_[0]+exit_start) ==
                (order.get("symbol","QQQ"), int(order["qty"]), int(order["entry_sec"]),
                 int(order["exit_sec"])), date, name, q, entry[0], exit_[0])
        debit = side(q * entry[1] * D("1.0001"), q, False)
        credit = side(q * exit_[1] * D(".9999"), q, True)
        require(0 < debit <= available, date, "funding")
        pnl = credit-debit
        observed = [float(published["ret"]), float(order["gross_bp"]), float(order["net_bp"])]
        expected = [pnl/capital, (exit_[1]/entry[1]-1)*10000, 10000*pnl/(q*entry[1])]
        for a,b in zip(observed, expected, strict=True):
            require(isclose(a, float(b), abs_tol=1e-10, rel_tol=1e-10), date, a, b)
        available -= debit
        receivable += credit
        capital += pnl
        require(capital==available+receivable, date, "balance")
        count += 1
    require(not fills and count>0, count, "unreconciled fills")
    terminal = 30000*prod(1+float(v["ret"]) for v in daily.values())
    require(abs(terminal-float(capital))<1e-6, terminal, capital)
    print(rule,"raw CSV check:", len(daily), "sessions,", count,
          "round trips, all decisions, shares, seconds and costs match.")
    print("Terminal equity USD", round(capital, 6))


if __name__ == "__main__":
    from argparse import ArgumentParser
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--cycle",action="store_true",help="also read results/cycle")
    parser.add_argument("--all", action="store_true", help="also review the other seven B paths")
    args=parser.parse_args()
    tape=recording()
    reconstruct(tape,"B.S")
    if args.all:
        prev={s:anchors(s) for s in TICKERS}
        reconstruct(tape,"B.L")
        for letter in ("G","H"):
            for name in TICKERS:
                reconstruct(tape,f"B.{letter}.{name}",prev)
    if args.cycle:
        reconstruct(tape,"M.B.QQQ")
