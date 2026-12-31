"""Independent order and cost check for every reset in start_checks.csv.gz.

Optional. Requires the hash-pinned primary panel and PyArrow, but no
imports from the trading engine or the portfolio restart generator.
"""
import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date
import hashlib
from math import ceil, isfinite
from pathlib import Path

from start_dates import HOME, RESULTS, close, records, verified


def clear(day):
    """No new settlement on federal holidays with an open equities market."""
    d = date.fromisoformat(day)
    monday = d.weekday() == 0
    return not (monday and d.month == 10 and 8 <= d.day <= 14 or
                d.month == 11 and (d.day == 11 or monday and d.day == 12))


def charge(quantity, buy, sell):
    def cents(v):
        return ceil(v*100-1e-10)
    commission = max(1., quantity/200.)
    fees = sum(cents(min(commission, .01*quantity*price)) for price in (buy, sell))
    fees += 2*cents(quantity*.000003)
    fees += cents(min(9.79, quantity*.000195))+cents(20.60/1e6*quantity*sell)
    entry = cents(min(commission, .01*quantity*buy))+cents(quantity*.000003)
    return entry/100, (fees-entry)/100


def one_day(orders, cash, slots, stress, tiers):
    """Compute signed cash flows, no borrowing or recycling across seats."""
    paid = received = gross = 0.
    fills = unknown = 0
    budget = cash/slots
    assert 0 < len(orders) <= slots
    mode = "late" if stress else "base"
    for r in orders:
        units = min(r["cap"], int(.90*budget/r["reference"]))
        entry, exit_ = r[mode+"_buy"], r[mode+"_sell"]
        if units == 0 or entry is None or not isfinite(entry):
            continue
        assert units > 0 and entry > 0 and isfinite(exit_) and exit_ > 0
        bps = tiers.get(r["symbol"], (4, 10))[int(stress)]
        gap = int(r[mode+"_sold"] == 390)
        buy = entry*(1+bps/10000)
        sell = exit_*(1-bps/10000-.005*gap)
        purchase, sale = charge(units, buy, sell)
        debit = units*buy+purchase
        if debit > budget:
            continue
        paid += debit
        received += units*sell-sale
        gross += units*(exit_-entry)
        fills += 1
        unknown += gap
    assert paid <= cash+1e-7
    return paid, received, gross, fills, unknown


def read_prices(path, calendar):
    import pyarrow.parquet as pq
    pins = dict(t.split("  ", 1)[::-1] for t in (HOME/"local_run.sha256").read_text().splitlines())
    if hashlib.sha256(path.read_bytes()).hexdigest() != pins["test/primary.parquet"]:
        raise ValueError("Wrong pinned panel")
    needed = ["day", "symbol", "rule", "reference", "cap"]
    needed += [p+"_"+c for p in ("base", "late") for c in ("buy", "sell", "sold")]
    orders = defaultdict(lambda: defaultdict(list))
    for batch in pq.ParquetFile(path).iter_batches(columns=needed):
        for r in batch.to_pylist():
            # The panel starts with the 22 exchange sessions of December 2014.
            if r["day"] >= 22:
                orders[r["rule"]][r["day"]-22].append(r)
    assert len(orders) == 42 and len(calendar) == 2827
    assert sum(len(v) for seq in orders.values() for v in seq.values()) == 89036
    return orders


def audit(rows, path):
    days = []
    for stage in ("develop", "validate", "test"):
        folder = RESULTS/("test" if stage == "test" else "validate")/stage
        days.extend(r["date"] for r in records(folder/"daily.csv.gz"))
    assert days == sorted(set(days))
    idx = {t: j for j, t in enumerate(days)}
    settling = [i for i, t in enumerate(days) if clear(t)]
    due = {i: settling[bisect_right(settling, i)] if i < settling[-1] else len(days)
           for i in range(len(days))}
    orders = read_prices(path, days)
    costs = {"core": (1, 3), "sector": (2, 6), "style": (2, 6)}
    funds = list(records(HOME/"etf_inputs.csv"))
    tiers = {r["symbol"]: costs.get(r["group"], (3, 8)) for r in funds}
    group_sizes = Counter(r["group"] for r in funds)
    assert len(tiers) == 41
    schedules = {k: sorted(v) for k, v in orders.items()}
    for row in rows:
        key = row["rule"]
        family, pool = key.split(".")
        slots = 3 if family in {"X", "N"} or key in {"P.add", "P.drop"} else 1
        if family in {"M", "V", "F"}:
            slots = group_sizes.get(pool, 1)
        stress = row["scenario"] == "stress_late"
        dates = schedules[key]
        active = dates[bisect_left(dates, idx[row["start"]]):bisect_right(dates, idx[row["end"]])]
        nav, gross, fills, unknown, planned = 30000., 0., 0, 0, 0
        pending = []
        for i in active:
            pending = [(d, v) for d, v in pending if d > i]
            cash = nav-sum(x[1] for x in pending)
            planned += len(orders[key][i])
            a, b, g, n, u = one_day(orders[key][i], cash, slots, stress, tiers)
            pending.append((due[i], b))
            gross += g
            nav += b-a
            fills += n
            unknown += u
        assert (planned, fills, unknown) == tuple(int(row[k]) for k in ("plans", "trades", "unresolved"))
        close(gross, row["gross_usd"], 2e-6)
        close(nav-30000, row["net_usd"], 2e-6)
    return len(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", type=Path, default=HOME/".cache/runs/test/primary.parquet")
    print("Independently verified reset orders and net proceeds:", audit(verified(), parser.parse_args().panel))
