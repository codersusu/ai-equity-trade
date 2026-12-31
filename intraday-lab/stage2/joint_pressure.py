"""Joint delay, participation and transaction cost sensitivity for retail accounts.

Use only the posted share-selection decisions, including unfilled ones.
The replay deliberately does not call ledger.replay_days or ledger.costs.
Check four prior paths in every account *before* opening the joint tests.
"""
import argparse
from collections import defaultdict
from dataclasses import dataclass
from itertools import product
import math
from pathlib import Path

import numpy as np
import pandas as pd

import inputs  # Set up the parent research package path before importing account.
from account import settle
from ledger import CAL, WINDOWS
from scoring import OUT, publish
from stock_rules import records

ERAS = ("develop", "validate", "test")
RULES = ("N.up", "N.down", "N.break", "X.sec")
POOLS = ("original", "member", "outside", "thin", "union")
CAPITALS = (3000, 10000, 30000, 100000)
COSTS = (10, 15, 40)
KEYS = ["window", "rule", "pool"]
IDS = ["date", "symbol"]
MARKS = "i symbol c14 cap15 o16 v16 x385 v385 t385 o20 v20 x387 v387 t387".split()


@dataclass(frozen=True)
class Case:
    cash: int
    bps: int
    delay: bool
    participation: bool


CONTROL = {"base": Case(30000, 4, False, False), "10k": Case(10000, 4, False, False),
           "stress_late": Case(30000, 10, True, False), "partial": Case(30000, 4, False, True)}


def read(path):
    return pd.read_csv(path, keep_default_na=False, low_memory=False, float_precision="round_trip")


def plan_rows(root):
    frames, paths = [], {}
    other = {n: read(root/"test"/("rerank_"+n)) for n in ("trades.csv.gz", "missed.csv", "daily.csv.gz")}
    for w in ERAS:
        target = root/("test" if w == "test" else "validate")/w
        old = read(target/"daily.csv.gz").set_index("date", verify_integrity=True)
        t = other["daily.csv.gz"]
        new = t[t.window.eq(w)].set_index("date", verify_integrity=True)
        pd.testing.assert_index_equal(old.index, new.index)
        paths[w] = old.join(new.drop(columns="window"), validate="1:1")
        for stem in ("trades", "missed"):
            a = read(target/(stem+".csv.gz")).assign(pool="original")
            b = other[stem+(".csv" if stem == "missed" else ".csv.gz")]
            for t in (a, b):
                sub = t[t.window.eq(w) & t.rule.isin(RULES)]
                if stem == "missed":
                    sub = sub.assign(qty=0, pnl=0.)
                else:
                    sub = sub.assign(reason="filled")
                frames.append(sub[KEYS+IDS+["qty", "pnl", "reason"]])
    orders = pd.concat(frames, ignore_index=True)
    assert not orders.duplicated(KEYS+IDS).any() and orders.pool.isin(POOLS).all()
    orders["i"] = CAL.dates.get_indexer(pd.to_datetime(orders.date))
    assert orders.i.gt(0).all() and CAL.full[orders.i].all()
    return orders.sort_values(KEYS+IDS).reset_index(drop=True), paths


def observations(orders):
    tables = []
    for m, g in orders.groupby(orders.date.str[:7], sort=True):
        keys = g[["i", "symbol"]].drop_duplicates()
        marks = records(m, "opening")[MARKS]
        t = keys.merge(marks, on=["i", "symbol"], validate="1:1")
        assert len(t) == len(keys) and t.c14.ge(10).all() and t.cap15.ge(1).all()
        tables.append(t)
    return orders.merge(pd.concat(tables, ignore_index=True), on=["i", "symbol"], how="left", validate="m:1")


def charge(x):
    return math.ceil(100*x-1e-10)/100.


def execute(row, slot, case):
    intended = int(.90*slot/row.c14)
    request = min(int(row.cap15), intended)
    buy, v, sell, volume, at = ((row.o20, row.v20, row.x387, row.v387, row.t387) if case.delay else
                               (row.o16, row.v16, row.x385, row.v385, row.t385))
    qty = request
    reason = "filled"
    if request < 1:
        reason = "size"
    elif not math.isfinite(buy):
        reason = "missing_entry"
    elif case.participation:
        qty = min(request, int(v*.01))
        if not qty:
            reason = "thin"
    fees = exchange = slip = surcharge = failure = gross = debit = credit = 0.
    short = high_sell = outage = 0
    if reason == "filled":
        assert buy > 0 and sell > 0 and v > 0 and 385+2*case.delay <= at <= 390
        short = int(qty < request)
        high_sell = int(qty > volume*.01)
        outage = int(at == 390)
        bps = .0001*case.bps
        pad = .001 if high_sell and case.participation else 0.
        penalty = .005 if outage else 0.
        paid = buy*(1+bps)
        got = sell*(1-bps-pad-penalty)
        ticket = max(1., .005*qty)
        c1, c2 = (charge(min(.01*qty*p, ticket)) for p in (paid, got))
        audit = charge(3e-6*qty)
        settlement = audit+charge(20.60e-6*qty*got)+charge(min(9.79, .000195*qty))
        debit = qty*paid+c1+audit
        credit = qty*got-c2-settlement
        fees = c1+c2
        exchange = settlement+audit
        slip = qty*(buy+sell)*bps
        gross = qty*(sell-buy)
        surcharge = qty*sell*pad
        failure = qty*sell*penalty
        if debit > slot:
            reason = "budget"
            fees = exchange = slip = surcharge = failure = gross = debit = credit = 0.
            short = high_sell = outage = 0
    if reason != "filled":
        qty = 0
    net = credit-debit
    assert abs(net-gross+fees+exchange+slip+surcharge+failure) < 1e-6
    status = (reason, intended, request, qty, int(intended > request), short, high_sell, outage)
    money = (gross, fees, exchange, slip, surcharge, failure, net)
    return debit, credit, status+money


FIELDS = ("reason intended requested qty capped reduced over_exit outage gross commission "
          "regulatory friction surcharge failure pnl").split()


def one_path(grid, schedule, case, *, control=False, details=False):
    reserve = value = case.cash
    outstanding = defaultdict(float)
    obs, records_ = [], []
    for day, maturity in grid:
        reserve += outstanding.pop(day, 0.)
        assert abs(reserve+sum(outstanding.values())-value) < 1e-5
        slot = reserve/3
        profit = 0.
        signals = schedule.get(day, [])
        assert len(signals) <= 3
        for row in signals:
            debit, credit, out = execute(row, slot, case)
            if control:
                assert row.reason == out[0] and row.qty == out[3] and abs(row.pnl-out[-1]) < 1e-5
            records_.append((day, row.symbol, *out))
            reserve -= debit
            outstanding[maturity] += credit
            profit += credit-debit
        assert reserve >= -1e-5 and value+profit > 0
        obs.append(profit/value)
        value += profit
    assert abs(reserve+sum(outstanding.values())-value) < 1e-5
    p = np.array(obs)
    if not details:
        return p, None
    t = pd.DataFrame(records_, columns=IDS+FIELDS)
    return p, t


def metrics(r, t, case):
    active = t[t.qty.gt(0)]
    pnl = active.pnl.sum()
    nav = np.cumprod(np.r_[1., 1+r])
    assert abs((nav[-1]-1)*case.cash-pnl) < 1e-5
    return dict(capital=case.cash, side_bp=case.bps, plans=len(t), trades=len(active),
                active=active.date.nunique(), missed=len(t)-len(active), no_volume=t.reason.eq("thin").sum(),
                capped=t.capped.sum(), reduced=active.reduced.sum(), high_exit=active.over_exit.sum(),
                unresolved=active.outage.sum(), requested=t.requested.sum(), bought=t.qty.sum(),
                gross_usd=active.gross.sum(), commission_usd=active.commission.sum(),
                regulatory_usd=active.regulatory.sum(), friction_usd=active.friction.sum(),
                surcharge_usd=active.surcharge.sum(), failure_usd=active.failure.sum(), net_usd=pnl,
                total_pct=100*(nav[-1]-1), max_dd_pct=100*(nav/np.maximum.accumulate(nav)-1).min(),
                ex_five_pct=100*(np.prod(1+np.sort(r)[:-5])-1))


def run(root=OUT, check=False):
    orders, paths = plan_rows(root)
    book = observations(orders)
    assert book.c14.notna().all()
    groups = {}
    calendars = {}
    for w, frame in paths.items():
        days = pd.to_datetime(frame.index)
        assert days.equals(CAL.dates[(CAL.dates >= WINDOWS[w][0]) & (CAL.dates <= WINDOWS[w][1])])
        calendars[w] = [(d, settle(a).strftime("%Y-%m-%d")) for d, a in zip(frame.index, days, strict=True)]
    for keys, t in book.groupby(KEYS):
        groups[keys] = by_day = defaultdict(list)
        for row in t.itertuples():
            by_day[row.date].append(row)
    for w, rule, pool in product(ERAS, RULES, POOLS):
        name = rule if pool == "original" else rule+"/"+pool
        for old, case in CONTROL.items():
            r, _ = one_path(calendars[w], groups.get((w, rule, pool), {}), case, control=old == "base")
            np.testing.assert_allclose(r, paths[w][name+"/"+old].astype(float), rtol=0., atol=1e-12)
    print("Independently matched 240 prior paths and", len(orders), "baseline plans", flush=True)
    if check:
        return
    results, examples, series = [], [], []
    for w in ERAS:
        daily = {}
        for rule, pool, dollars, bps in product(RULES, POOLS, CAPITALS, COSTS):
            sample = groups.get((w, rule, pool), {})
            case = Case(dollars, bps, True, True)
            r, trades = one_path(calendars[w], sample, case, details=True)
            out = dict(window=w, rule=rule, pool=pool)
            results.append({**out, **metrics(r, trades, case)})
            daily[f"{rule}/{pool}/{dollars}/{bps}"] = r
            if (dollars, bps) == (30000, 10) and len(trades):
                examples.append(trades.assign(**out))
        series.append(pd.DataFrame(daily, index=paths[w].index).reset_index().assign(window=w))
        print("Replayed simultaneous pressures", w, flush=True)
    dest = root/"test"
    publish(pd.DataFrame(results), dest/"joint_summary.csv", precision="%.15g")
    publish(pd.concat(examples, ignore_index=True), dest/"joint_orders.csv.gz", precision="%.14g")
    publish(pd.concat(series, ignore_index=True), dest/"joint_daily.csv.gz", precision="%.16g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--check", action="store_true", help="reproduce only previously published accounts")
    run(**vars(cli.parse_args()))
