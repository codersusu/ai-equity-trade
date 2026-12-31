"""Exact expected effects of pool size vs pool composition. Diagnostic only.

All C(n,k) portfolios are integrated out analytically. A ticket is sized
against a fresh $30k every morning so its dollar outcome is independent of
the other draws. No compounding, cross-day borrowing or posterior filtering.
"""
import argparse
from functools import lru_cache
from math import comb
from pathlib import Path

import numpy as np
import pandas as pd

from bars import MONTHS
from fund_rules import load_panel, make_plan
from inputs import CACHE
from issuers import load_issuers
from ledger import CAL, WINDOWS, ETF_CLASS, costs, window_days
from panels import read_panel
from pools import EQUITY, GROUPS
from scoring import OUT, publish
from rank_effect import Ranking
from stats import circular
from stock_rules import decision, masks, prepare_month

FRESH = 30_000.
KEYS = ["selected", "fills", "notional", "gross", "cost", "pnl", "score", "outages", "outside"]
SPLITS = ["develop", "validate", "test"]
ROSTER = []
for name, ks in [("X.eligible", [65, 100, 500, "full"]), ("X.in", [65, "full"]), ("X.out", [65, "full"]),
                 ("B.draw", [3, 12, 30, 39]), ("B.list", [3, 12, 30, 39])]:
    ROSTER.extend(f"{name}.{k}" for k in ks)
PAIRS = [
    ("X.eligible.100", "X.eligible.65"), ("X.eligible.500", "X.eligible.65"), ("X.eligible.full", "X.eligible.65"),
    ("X.out.65", "X.in.65"), ("X.out.full", "X.in.full"),
    ("B.draw.12", "B.draw.3"), ("B.draw.30", "B.draw.3"), ("B.draw.39", "B.draw.3"),
    ("B.list.12", "B.draw.12"), ("B.list.30", "B.draw.30")]


@lru_cache(maxsize=16384)
def inclusion(n, k, ahead, slots):
    """Probability a given name is in the first slots in a k-subset of n."""
    assert 0 <= k <= n and 0 <= ahead < n and slots > 0
    if not k:
        return 0.
    if n == k:
        return float(ahead < slots)
    ways = sum(comb(ahead, r)*comb(n-1-ahead, k-1-r) for r in range(min(k, slots)))
    return ways/comb(n, k)


def stock_weights(n, size, candidates):
    assert 0 <= candidates <= n
    k = min(n, size)
    return np.array([inclusion(n, k, j, 3) for j in range(candidates)])


def breadth_weights(n, k, better):
    """Keep the top core name unless any of the better outsiders was drawn."""
    assert 0 <= better <= n and 0 <= k <= n
    core = comb(n-better, k)/comb(n, k)
    row = np.array([core]+[inclusion(n, k, j, 1) for j in range(better)])
    assert abs(row.sum()-1) < 1e-12
    return row


def ticket(p, pair, slots, outside):
    unit = FRESH/slots
    qty = min(int(.90*unit/p.reference), p.cap)
    miss = np.array([1., 0, 0, 0, 0, 0, 0, 0, 0])
    if not qty or not np.isfinite(pair.buy):
        return miss
    assert np.isfinite(pair.sell) and pair.sell > 0
    a, b, ct = costs(qty, pair, "base", ETF_CLASS.get(p.symbol, "stock"))
    if a > unit:
        return miss
    return np.array([1., 1., qty*pair.buy, ct[0], sum(ct[1:]), b-a, p.score,
                     float(pair.sold == 390), float(outside)])


def declared(main):
    return {name: {(p.plan.day, p.plan.symbol) for p in main[name]}
            for name in ["B.3", "B.12", "B.30", "B.39", "X.sec", "X.ex"]}


def stock_mixture(bank, check, end, audit=None):
    issuers = load_issuers(end)
    for month in MONTHS[1:]:
        if month > end[:7]:
            break
        panel = prepare_month(month, issuers)
        if audit is not None:
            audit.stock(panel)
        frame = panel.info
        mask, score = masks(frame)["X.sec"]
        active = frame.loc[mask, ["i", "sp", "symbol"]].assign(value=score[mask])
        ordered = active.sort_values(["i", "value", "symbol"], ascending=[True, False, True])
        initial = panel.stats.set_index("i")
        for i, rows in ordered.groupby("i"):
            n = int(initial.at[i, "sec_liquid"])
            outside = int(initial.at[i, "ex_liquid"])
            sp = rows.sp.to_numpy()
            tickets = []
            for j, r in rows.iterrows():
                p = decision(frame, j, r.value, "X.sec")
                tickets.append(ticket(p, panel.observe(p, False), 3, not r.sp))
            payoff = np.array(tickets)
            for label, population, eligible, draws, key in [
                  ("X.eligible", n, np.ones(len(rows), dtype=bool), [65, 100, 500, "full"], "X.sec"),
                  ("X.in", n-outside, sp, [65, "full"], None),
                  ("X.out", outside, ~sp, [65, "full"], "X.ex")]:
                if key:
                    for s in rows.loc[eligible, "symbol"].iloc[:3]:
                        check[key].remove((i, s))
                arms = payoff[eligible]
                for size in draws:
                    k = population if size == "full" else size
                    weight = stock_weights(population, k, len(arms))
                    bank[f"{label}.{size}"][i] = weight @ arms
        if month.endswith("-12"):
            print("stock subsets through", month, flush=True)


def fund_mixture(bank, check, end, audit=None):
    panel = load_panel(end)
    names = sorted(EQUITY)
    core = set(GROUPS["core"])
    sectors = set(GROUPS["sector"]) | core
    thirty = sectors | set(GROUPS["industry"]) | set(GROUPS["style"])
    lists = {3: core, 12: sectors, 30: thirty, 39: set(names)}
    moves = np.column_stack([panel.quotes[s].close[:, 59]/panel.quotes[s].close[:, 0]-1
                             for s in names])
    for i, row in enumerate(moves):
        if not CAL.full[i] or not all(row[names.index(s)] > 0 for s in core):
            continue
        ranking = sorted([(s, v) for s, v in zip(names, row, strict=True) if np.isfinite(v)],
                         key=lambda r: (-r[1], r[0]))
        if audit is not None:
            audit.funds(panel, i, ranking, lists, core)
        better = next(j for j, (s, v) in enumerate(ranking) if s in core)
        # Reorder into best core first, then all outsiders that can beat it.
        potential = [ranking[better]]+ranking[:better]
        tickets = {}
        for s, v in potential:
            p = make_plan(panel, i, s, 60, 386, v)
            tickets[s] = ticket(p, panel.observe(p, False), 1, s not in core)
        payoff = np.array(list(tickets.values()))
        for size, fixed in lists.items():
            w = breadth_weights(36, size-3, better)
            bank[f"B.draw.{size}"][i] = w @ payoff
            winner = next(s for s, v in ranking if s in fixed)
            check[f"B.{size}"].remove((i, winner))
            bank[f"B.list.{size}"][i] = tickets[winner]
    for size in [3, 39]:
        np.testing.assert_array_equal(bank[f"B.draw.{size}"], bank[f"B.list.{size}"])


def diagnostics(bank, w):
    days = window_days(w)
    series = {}
    rows = []
    for label, values in bank.items():
        table = pd.DataFrame(values[days], index=CAL.dates[days], columns=KEYS)
        t = table.sum()
        v = table.pnl/FRESH
        series[label] = v
        assert np.allclose(table.gross-table.cost, table.pnl)
        rows.append(dict(window=w, pool=label, sessions=len(table), signals=t.selected, fills=t.fills,
                    outages=t.outages, exposure_pct=t.notional/FRESH/len(table)*100,
                    avg_score=t.score/t.fills, outside_pct=t.outside/t.fills*100,
                    gross_per_notional_bp=t.gross/t.notional*1e4,
                    cost_per_notional_bp=t.cost/t.notional*1e4,
                    net_per_notional_bp=t.pnl/t.notional*1e4, gross_day_bp=t.gross/FRESH/len(v)*1e4,
                    cost_day_bp=t.cost/FRESH/len(v)*1e4, net_day_bp=v.mean()*1e4,
                    ex5_day_bp=(v.sum()-v.nlargest(5).sum())/len(v)*1e4))
    comparisons = []
    for a, b in PAIRS:
        delta = series[a]-series[b]
        interval = circular(delta)
        comparisons.append(dict(window=w, alternative=a, reference=b, delta_bp=delta.mean()*1e4,
                         low_bp=interval["low_bp"], high_bp=interval["high_bp"]))
    daily = pd.DataFrame(series)
    return rows, comparisons, daily.rename_axis("date").reset_index()


def run(root=OUT):
    main = read_panel(CACHE/"runs"/"test"/"primary.parquet")
    book = {name: np.zeros((len(CAL.dates), len(KEYS))) for name in ROSTER}
    check = declared(main)
    end = WINDOWS["test"][1]
    audit = Ranking(main, ticket, KEYS, FRESH)
    fund_mixture(book, check, end, audit)
    stock_mixture(book, check, end, audit)
    audit.report(root)
    if any(check.values()):
        raise ValueError(f"Unmatched registered decisions: { {k: len(v) for k,v in check.items()} }")
    rows, comparisons, data = [], [], []
    for w in SPLITS:
        a, b, c = diagnostics(book, w)
        rows.extend(a)
        comparisons.extend(b)
        data.append(c)
    publish(pd.DataFrame(rows), root/"test/size_composition.csv")
    publish(pd.DataFrame(comparisons), root/"test/size_contrasts.csv")
    publish(pd.concat(data), root/"test/size_daily.csv.gz", precision="%.17g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    run(**vars(cli.parse_args()))
