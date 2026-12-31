"""Change the observation grid and execution clock one at a time (PLAN §22).

Use completed buckets only. The existing minute-level decisions, share
counts, order failures and full return series are controls. Re-rank every
subset instead of dropping fills from an old ledger.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import earlier
import gap_edges as edges
import news_pools as pools
import opening_capacity as capacity
import resolution_io as io
import stock_rules as primary
from issuers import ORD, load_issuers
from ledger import CAL, WINDOWS
from scoring import OUT, publish

KEYS = edges.KEYS
NAMES = pools.NAMES
OPTIONS = ("original", *pools.POOLS)
CASES = capacity.CASES
LABELS = ["window", "signal", "execution", "rule", "pool"]
RANKED = KEYS+["band", "position", "member", "room", "cik"]


def read_month(m, kind):
    t = pd.read_parquet(io.FOLDER/f"{m}-{kind}.parquet")
    t["i"] = CAL.dates.get_indexer(io.bars.calendar(m).dates)[t.pop("day").to_numpy()]
    assert t.i.ge(0).all()
    return t


def coarser(m, src):
    """Use only the first three buckets and strictly prior days for decisions."""
    j = io.MONTHS.index(m)
    days = CAL.dates.get_indexer(io.bars.calendar(m).dates)
    days = days[CAL.full[days]]
    earlier_days = np.flatnonzero(CAL.full[:days[0]])[-20:]
    block = [read_month(k, "history") for k in io.MONTHS[max(0, j-2):j+1]]
    data = pd.concat(block, ignore_index=True)
    data = data[data.i.ge(earlier_days[0])].copy()
    keep = np.r_[earlier_days, days]
    assert set(keep) == set(data.i.unique()) and len(earlier_days) == 20
    marks = read_month(m, "orders")
    early = ["i", "symbol", *primary.EARLY]
    g = marks[early].merge(data[["i", "symbol", "dv15"]], on=["i", "symbol"],
                           how="left", validate="1:1")
    names = pd.Index(sorted(g.symbol.unique()))
    a = np.searchsorted(keep, g.i)
    b = names.get_indexer(g.symbol)
    data.loc[data.bars < 60, "dollars"] = np.nan
    lags = {}
    for value in ("dollars", "dv15", "close"):
        x = primary.levels(data, keep, names, value)
        lags[value] = x[a-1, b] if value == "close" else primary.rolling_med(x)[a, b]
    codes = src.identity.symbols.get_indexer(g.symbol)+1
    g["cik"], g["sic"] = src.identity.resolve(codes, ORD[g.i])
    g.loc[g.symbol.isin(primary.FUNDS), ["cik", "sic"]] = 0
    g["liquidity"] = lags["dollars"]
    g["rv"] = g.dv15/lags["dv15"]
    g["gap"] = (g.o0/lags["close"]-1).where(CAL.full[g.i.to_numpy()-1])
    g["early"] = g.c14/g.o0-1
    g["breakout"] = g.c4.gt(g.o0) & g.c14.gt(g.h5)
    g["rich"] = g.c14.ge(10.) & g.dv15.ge(500000.) & g.cap15.ge(1.)
    g["sec"] = g.rich & g.liquidity.ge(20e6) & g.cik.gt(0) & g.sic.gt(0)
    events = src.events[src.events.i.isin(days) & src.events.kind.eq("results")]
    g = g.merge(events[["i", "symbol", "cik", "accession"]], how="left",
                on=["i", "symbol", "cik"], validate="1:1", sort=False)
    return capacity.broad(g, CAL.dates), marks


def memberships(t, days):
    matrix = earlier.members(days)
    i = matrix.index.get_indexer(t.date)
    col = matrix.columns.get_indexer(t.symbol)
    assert (i >= 0).all()
    return (col >= 0) & matrix.to_numpy()[i, col]


def main_data(months=io.MONTHS[1:]):
    src = load_issuers(WINDOWS["test"][1])
    slides = {1: [], 5: []}
    ticks = []
    for m in months:
        one = primary.prepare_month(m, src).info.rename(columns={"known": "cik", "results": "accession"})
        one = capacity.broad(one, CAL.dates)
        five, prices = coarser(m, src)
        prices["date"] = CAL.dates[prices.i]
        for k, table in [(1, one), (5, five)]:
            roster = table[table.band.ne("unknown")].copy()
            slides[k].append(roster)
        used = pd.concat([one[KEYS], five[KEYS]], ignore_index=True).drop_duplicates()
        marked = used.merge(prices, on=KEYS, how="inner", validate="1:1")
        assert len(used) == len(marked)
        ticks.append(marked)
        if m.endswith("-12"):
            print("Signal grids prepared through", m, flush=True)
    days = CAL.dates[CAL.dates.to_period("M").astype(str).isin(months)]
    market = pd.concat(ticks, ignore_index=True).set_index(KEYS, verify_integrity=True)
    sample = {k: pd.concat(v, ignore_index=True) for k, v in slides.items()}
    for k, t in sample.items():
        t["member"] = memberships(t, days)
        if k == 1:
            assert t.member.eq(t.sp).all()
    one = market[["m_"+c for c in io.ONE]].copy()
    one.columns = io.ONE
    return days, sample, {1: one, 5: market[io.FIVE]}


def recent():
    for w, days, t, marks, _ in edges.short_history(capacity.broad):
        t = t[t.band.ne("unknown")].copy()
        t["member"] = memberships(t, days)
        prices = t[KEYS].join(marks, validate="1:1").set_index(KEYS, verify_integrity=True)
        yield w, days, {5: t}, {5: prices[io.FIVE]}


def rank_grid(t, name):
    frame = capacity.ranked(t, name)
    assert frame.index.is_unique and not frame.duplicated(KEYS).any()
    return frame.join(t[["member", "cik"]], validate="1:1")[RANKED]


def gate(t, pool):
    base = t.band.eq("regular")
    thin = t.band.eq("low")
    masks = {"original": base, "member": base & t.member,
             "outside": base & ~t.member, "thin": thin, "union": base | thin}
    return t[masks[pool]].groupby("date", sort=False).head(3).index


def targets(data, ranks, rule, pool, quotes, execution):
    idx = gate(ranks, pool)
    decisions = data.loc[idx].assign(rule=rule)
    seq = pd.MultiIndex.from_frame(decisions[KEYS])
    assert seq.isin(quotes.index).all()
    available = quotes.loc[seq].reset_index(drop=True)
    available.index = decisions.index
    if execution == 1:
        fixed = list(pools.attach(decisions, available, rule))
    else:
        fixed = decisions.join(available, validate="1:1")
    return fixed, idx


def account(fixed, rule, case, days, cash):
    r, filled, missed = edges.account(fixed, rule, case, days, cash)
    if not len(filled):
        orders = missed[KEYS+["reason"]].assign(qty=0, outage=0, gross=0., costs=0., pnl=0.)
    else:
        orders = edges.orders_frame(filled, missed)
    assert len(orders) == len(fixed) and r.index.equals(days)
    return r, orders


def base_book(daily, filled, failed, name, pool):
    def part(table):
        tags = table.rule.eq(name)
        if pool != "original":
            tags &= table.pool.eq(pool)
        return table[tags]
    freq = name if pool == "original" else name+"/"+pool
    q = part(filled)[KEYS+["qty"]].assign(reason="filled")
    m = part(failed)[KEYS+["reason"]].assign(qty=0)
    return ({c: daily[f"{freq}/{c}"] for c in CASES},
            pd.concat([q, m], ignore_index=True).sort_values(KEYS).reset_index(drop=True))


def references(root, w):
    daily, ok, no = edges.controls(root, w)
    original = {(name, "original"): base_book(daily, ok, no, name, "original") for name in NAMES}
    if w != "test":
        return original
    def load(file):
        t = pd.read_csv(root/"test"/("rerank_"+file), keep_default_na=False,
                        float_precision="round_trip", low_memory=False)
        return t[t.window.eq(w)]
    ok, no = load("trades.csv.gz"), load("missed.csv")
    daily = load("daily.csv.gz").set_index("date")
    daily.index = pd.DatetimeIndex(daily.index)
    return original | {(n, p): base_book(daily, ok, no, n, p) for n in NAMES for p in pools.POOLS}


def check_control(ref, returns, orders, case):
    path, filled = ref
    np.testing.assert_allclose(returns, path[case].to_numpy(dtype=float), rtol=0., atol=1e-14)
    if case == "base":
        sel = KEYS+["qty", "reason"]
        actual = orders[sel].copy()
        if len(actual):
            actual["date"] = actual.date.dt.strftime("%Y-%m-%d")
        assert filled[sel].to_numpy().tolist() == actual.to_numpy().tolist()


def summarize(r, orders, capital=30000.):
    cash = (1+r).cumprod().shift(1, fill_value=1.)*capital
    t = orders[orders.qty.gt(0)]
    pnl = t.pnl.sum()
    equity = np.cumprod(np.r_[1., 1+r.to_numpy()])
    np.testing.assert_allclose((equity[-1]-1)*capital, pnl, atol=1e-6, rtol=1e-12)
    lead, ex = 0, r
    if len(t):
        exposure = t.pnl/cash.loc[t.date].to_numpy()
        totals = exposure.groupby(t.cik).sum().sort_index()
        if totals.max() > 0.:
            lead = totals.idxmax()
            leg = exposure[t.cik.eq(lead)].groupby(t.date).sum()
            ex = r.sub(leg, fill_value=0.)
    return dict(days=len(r), signals=len(orders), room=int(orders.room.sum()), trades=len(t),
                active=t.date.nunique(), issuers=t.cik.nunique(), missed=len(orders)-len(t),
                unresolved=t.outage.sum(), gross_usd=t.gross.sum(), costs_usd=t.costs.sum(), net_usd=pnl,
                total_pct=(equity[-1]-1)*100, max_dd_pct=(equity/np.maximum.accumulate(equity)-1).min()*100,
                ex_five_pct=((1+r.drop(r.nlargest(5).index)).prod()-1)*100,
                lead_cik=lead, ex_cik_pct=((1+ex).prod()-1)*100)


def evaluate(w, days, sets, marks, root):
    ref = references(root, w)
    cash = pools.settle_book(CAL, w) if w == "test" else None
    profiles, logs, candidates, daily = [], [], [], {}
    rankings = {(k, n): rank_grid(df, n) for k, df in sets.items() for n in NAMES}
    for (k, n), r in rankings.items():
        candidates.append(r.assign(window=w, signal=k, rule=n))
    crosses = [(1, 1), (1, 5), (5, 1), (5, 5)] if w == "test" else [(5, 5)]
    for signal, execution in crosses:
        # In a recent window, finish all four original controls before any
        # alternative pool. In the holdout the complete 1x1 grid is a control.
        for pool in OPTIONS:
            for name in NAMES:
                ranks = rankings[signal, name]
                fixed, idx = targets(sets[signal], ranks, name, pool, marks[execution], execution)
                compare = rankings[1, name] if w == "test" else ranks
                other = gate(compare, pool if w == "test" else "original")
                both = ranks.loc[idx, KEYS].merge(compare.loc[other, KEYS], on=KEYS, validate="1:1")
                for case in CASES:
                    r, ledger = account(fixed, name, case, days, cash if execution == 1 else None)
                    if (signal == execution == 1) or (w != "test" and pool == "original"):
                        check_control(ref[name, pool], r, ledger, case)
                    tag = dict(window=w, signal=signal, execution=execution, rule=name, pool=pool)
                    daily[f"{signal}/{execution}/{name}/{pool}/{case}"] = r
                    if not len(ledger):
                        ledger = ledger.assign(date=pd.Series(dtype="datetime64[ns]"))
                    orders = ledger.merge(ranks, on=KEYS, how="left", validate="1:1")
                    assert orders.position.notna().all()
                    profiles.append(dict(**tag, scenario=case, common=len(both), comparator=len(other),
                                         **summarize(r, orders)))
                    if case == "base" and len(orders):
                        logs.append(orders.assign(**tag))
            if pool == "original" and w != "test":
                print("Verified recent controls", w, flush=True)
        print("Checked", w, "signal", signal, "execution", execution, flush=True)
    return (pd.DataFrame(profiles), pd.concat(logs, ignore_index=True),
            pd.concat(candidates, ignore_index=True), pd.DataFrame(daily).reset_index(names="date").assign(window=w))


def run(root=OUT, scope="all"):
    jobs = []
    if scope != "recent":
        io.run()
        jobs.append(evaluate("test", *main_data(), root))
    if scope != "test":
        for info in recent():
            jobs.append(evaluate(*info, root))
    if scope == "all":
        dest = root/"test"
        for k, file in enumerate(("summary.csv", "orders.csv.gz", "candidates.csv.gz", "daily.csv.gz")):
            table = pd.concat([t[k] for t in jobs], ignore_index=True)
            publish(table, dest/("resolution_"+file), precision="%.16g")
    return jobs


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--scope", choices=["all", "recent", "test"], default="all")
    run(**vars(cli.parse_args()))
