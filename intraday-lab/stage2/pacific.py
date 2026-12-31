"""Independent cash-only simulations in yen and Canadian dollars, §§32–33."""
import argparse
from bisect import bisect_left
from collections import defaultdict
from math import ceil, floor, isfinite
from pathlib import Path

import numpy as np
import pandas as pd

from pacific_io import TORONTO, SESSION, check
from pacific_signals import JP_DAYS, tokyo, toronto
from scoring import OUT, publish

START = {"jp": 4500000., "ca": 40000.}
SCENARIOS = {"jp": ["free", "base", "stress", "tick", "joint"],
             "ca": ["free", "base", "stress", "lot", "joint"]}
TICKS = [3000, 5000, 30000, 50000, 300000, 500000, 3000000, 5000000, 30000000, 50000000]
INCREMENTS = [1, 5, 10, 50, 100, 500, 1000, 5000, 10000, 50000, 100000]


def commission(price, qty, place, case):
    if case == "free":
        return 0.
    if place == "jp":
        return float(ceil(max(80, price*qty*.0008)*1.1-1e-10))
    return ceil(min(.005*price*qty, max(1., .01*qty))*100-1e-10)/100.


def friction(price, place, case):
    """Per share in local currency, inclusive of half-spread/slippage."""
    if case == "free":
        return 0.
    if place == "ca":
        return price*(8 if case in ("joint", "stress") else 3)/1e4
    cost = price*(10 if case in ("joint", "stress") else 4)/1e4
    if case in ("joint", "tick"):
        cost = max(cost, INCREMENTS[bisect_left(TICKS, price)])
    return cost


def clock(place, idx):
    minute = SESSION[place][idx]
    return f"{minute//60:02d}:{minute%60:02d}"


def order(z, place, case, budget):
    lot = 100 if place == "jp" or case == "lot" else 1
    planned = (lot*floor(min(.9*budget/z.reference, .01*z.known_volume)/lot)
               if isfinite(z.known_volume) else 0)
    late = case == "joint"
    idx = int(z.entry_id)+int(late)
    px, volume = (z.late, z.late_v) if late else (z.buy, z.buy_v)
    row = dict(symbol=z.symbol, rank=z.rank, lot=lot, planned=planned, filled=0,
               entry=clock(place, idx), exit_plan=clock(place, int(z.exit_id)+int(late)),
               gross=0., commission=0., friction=0., extra=0., haircut=0., debit=0., credit=0.,
               pnl=0., entry_over=0, exit_over=0, unresolved=0, postponed=0)
    if not planned:
        return dict(**row, status="size")
    if not isfinite(px):
        return dict(**row, status="missing_entry")
    assert px > 0 and volume > 0
    q = min(planned, lot*floor(.01*volume/lot)) if late else planned
    if q <= 0:
        return dict(**row, status="capacity")
    buy_cost = friction(px, place, case)
    buy_fee = commission(px+buy_cost, q, place, case)
    debit = (px+buy_cost)*q+buy_fee
    if debit > budget:
        return dict(**row, status="budget")
    exit_id = int(z.exit_id)
    end_missing = not isfinite(z.sell)
    if late or end_missing:
        last, size = z.end, z.end_v
        exit_id += 1
    else:
        last, size = z.sell, z.sell_v
    missing = not isfinite(last)
    if missing:
        assert int(z.last_id) >= idx
        last = z.last
    assert last > 0 and (missing or size > 0)
    risk = not missing and q > .01*size
    penalty = .005*last if missing else 0.
    if late and missing:
        penalty = max(penalty, last-.95*px)
    extra = .001*last if late and risk else 0.
    sell_cost = friction(last, place, case)
    achieved = last-sell_cost-extra-penalty
    assert achieved > 0
    sell_fee = commission(achieved, q, place, case)
    credit = q*achieved-sell_fee
    net = credit-debit
    row.update(status="partial" if q < planned else "filled", filled=q,
               exit_mark=clock(place, exit_id if not missing else int(z.last_id)),
               entry_price=px, entry_volume=volume, exit_price=last, exit_volume=size,
               gross=(last-px)*q, commission=buy_fee+sell_fee, friction=(buy_cost+sell_cost)*q,
               extra=extra*q, haircut=penalty*q, debit=debit, credit=credit, pnl=net,
               entry_over=int(q > .01*volume), exit_over=int(risk), unresolved=int(missing),
               postponed=int(not late and end_missing and not missing))
    assert abs(net-row["gross"]+row["commission"]+row["friction"]+row["extra"]+row["haircut"]) < 1e-6
    return row


def cashbook(place, tags, by_day):
    """Do not spend sale proceeds before settlement, including overnight skips."""
    days, seats, lag = (JP_DAYS, 3, 2) if place == "jp" else (TORONTO, 1, 1)
    cash = equity = START[place]
    queue = defaultdict(float)
    accounts, orders = [], []
    for i, d in enumerate(days):
        cash += queue.pop(i, 0.)
        assert abs(equity-cash-sum(queue.values())) < 1e-6
        before = cash
        pnl = 0.
        assert len(by_day.get(d, ())) <= seats
        for z in by_day.get(d, ()):
            item = order(z, place, tags["scenario"], before/seats)
            cash -= item["debit"]
            queue[i+lag] += item["credit"]
            pnl += item["pnl"]
            orders.append(dict(**tags, date=d, **item))
        assert cash >= -1e-6 and equity+pnl > 0
        accounts.append(dict(**tags, date=d, nav=equity, settled=before, debit=before-cash,
                             credit=before-cash+pnl, pnl=pnl, ret=pnl/equity))
        equity += pnl
    return orders, accounts


def summary(place, tags, orders, accounts):
    trades = [r for r in orders if r["filled"]]
    r = np.array([a["ret"] for a in accounts])
    w = np.cumprod(np.r_[1., 1+r])
    net = sum(a["pnl"] for a in accounts)
    assert abs((w[-1]-1)*START[place]-net) < 1e-5
    ticker = defaultdict(float)
    for t in trades:
        ticker[t["symbol"]] += t["pnl"]
    best = max(ticker, key=ticker.get, default="")
    greatest = ticker.get(best, 0.)
    aggregate = {field: sum(float(z[field]) for z in orders)
                 for field in ("gross", "commission", "friction", "extra", "haircut", "entry_over",
                               "exit_over", "unresolved", "postponed", "planned", "filled")}
    reasons = {k: sum(z["status"] == k for z in orders) for k in ("size", "missing_entry", "capacity", "budget", "partial")}
    return dict(**tags, sessions=len(r), signals=len(orders), trades=len(trades), active=len(set(x["date"] for x in trades)),
                symbols=len(ticker), **reasons, **aggregate, pnl=net, total_pct=(w[-1]-1)*100,
                max_dd_pct=(w/np.maximum.accumulate(w)-1).min()*100, ex_top_pct=(w[-1]/(1+r.max())-1)*100,
                ex_five_pct=(np.prod(1+np.sort(r)[:-5])-1)*100, best=best, best_pnl=greatest,
                ex_symbol_pnl=net-greatest)


def simulate(data, place):
    orders, accounts, totals = [], [], []
    for (rule, window), dates in data["eligible"].groupby(["rule", "window"]):
        p = data["plans"]
        selected = p.loc[p.rule.eq(rule) & p.window.eq(window)]
        by_day = defaultdict(list)
        for z in selected.itertuples(index=False):
            by_day[z.date].append(z)
        assert len(dates) == (len(JP_DAYS) if place == "jp" else len(TORONTO))
        assert len(selected) == int(dates.eligible.clip(upper=(3 if place == "jp" else 1)).sum())
        for case in SCENARIOS[place]:
            tags = dict(rule=rule, window=window, scenario=case)
            o, a = cashbook(place, tags, by_day)
            totals.append(summary(place, tags, o, a))
            orders.extend(o)
            accounts.extend(a)
    data.update(orders=pd.DataFrame(orders), accounts=pd.DataFrame(accounts), summary=pd.DataFrame(totals))
    return data


def run(root=OUT):
    for place, name, signal in [("jp", "tokyo", tokyo), ("ca", "toronto", toronto)]:
        check(place)
        data = simulate(signal(), place)
        for field, frame in data.items():
            suffix = ".csv" if field == "summary" else ".csv.gz"
            publish(frame, root/"test"/f"{name}_{field}{suffix}", precision="%.17g")
        print(name, len(data["summary"]), "paths", len(data["orders"]), "orders", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
