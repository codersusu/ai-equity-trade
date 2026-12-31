"""Recreate §43 from published fixed-dollar receipts, without loading market data.

The simulator averages permutations of inclusion weights. This check uses
subset-size coefficients and expected dollars for each coalition instead.
"""
import argparse
from collections import defaultdict
from itertools import combinations
from math import comb, isclose, isfinite
from pathlib import Path

import numpy as np

from verify_stage import OUT, adjust, csv, resample

CASES = ("base", "stress_late")
NAMES = ("N.up", "N.down", "N.break")
FACTORS = ("gap", "drift", "breakout", "volume", "rank")


def check(a, b):
    assert isclose(a, b, rel_tol=1e-10, abs_tol=1e-8), (a, b)


def decompose(values, filters, k):
    p = len(filters)
    means = {}
    for size in range(p+1):
        for names in combinations(filters, size):
            ids = set(range(len(values))).intersection(*(filters[a] for a in names))
            assert len(ids) >= k > 0
            means[frozenset(names)] = k*sum(values[i] for i in sorted(ids))/len(ids)
    return {f: sum((means[group | {f}]-m)/(p*comb(p-1, len(group)))
                   for group, m in means.items() if f not in group) for f in filters}


def verify(root):
    path = root/"test"
    tickets = csv(path, "component_tickets.csv.gz")
    report = csv(path, "component_summary.csv")
    daily = csv(path, "component_daily.csv.gz")
    orig = csv(path, "capacity_orders.csv.gz")
    candidates = csv(path, "capacity_candidates.csv.gz")
    days = csv(path, "capacity_daily.csv.gz")[["window", "date"]]
    periods = ("earlier", "develop", "validate", "test", "summer", "later")
    assert set(days.window) == set(periods) == set(tickets.window)
    assert not tickets.duplicated(["date", "symbol"]).any() and days.date.is_unique
    assert tickets.accession.notna().all() and tickets.cik.gt(0).all()
    assert np.isfinite(tickets[["rv", "early"]]).all().all() and tickets.rv.gt(0).all()
    assert len(report) == len(periods)*len(CASES)*len(NAMES)
    assert daily.set_index(["window", "date", "rule", "scenario"]).index.is_unique
    expected = defaultdict(list)
    for x in candidates.sort_values("position").itertuples():
        if x.band == "regular" and x.rule in NAMES:
            expected[x.window, x.date, x.rule].append(x.symbol)
    controls = {(r.window, r.date, r.rule, r.symbol): r for r in orig.itertuples()
                if r.rule in NAMES and r.pool == "original"}
    assert len(daily) == len(expected)*2
    panels = defaultdict(list)
    for row in tickets.itertuples():
        panels[row.window, row.date].append(row)
        for scenario in CASES:
            qty, why, gross, cost, net, gap = [getattr(row, scenario+"_"+tag)
                for tag in ("qty", "reason", "gross", "cost", "net", "outages")]
            assert why in ("filled", "missing_entry", "budget", "size")
            assert (qty > 0) == (why == "filled") and 0 <= gap <= min(1, qty)
            assert cost > 0 if qty else gross == cost == 0
            check(gross-cost, net)
    identical = 0
    for r in daily.itertuples():
        index = (r.window, r.date, r.rule)
        records = panels[index[:2]]
        if r.rule == "N.break":
            conditions = {"breakout": lambda a: a.breakout}
        else:
            records = [a for a in records if isfinite(a.gap)]
            sign = 1 if r.rule == "N.up" else -1
            conditions = {"gap": lambda a: .02 <= a.gap*sign <= .2, "drift": lambda a: a.early > 0}
        conditions["volume"] = lambda a: a.rv >= 2
        ok = {f: {i for i, a in enumerate(records) if flag(a)} for f, flag in conditions.items()}
        good = sorted(set.intersection(*ok.values()), key=lambda i: (-records[i].rv, records[i].symbol))
        selected = good[:3]
        assert [records[i].symbol for i in good] == expected[index]
        k = len(selected)
        assert k == r.slots and r.names == len(records) and len(good) == r.qualified
        if r.scenario == "base":
            for i in selected:
                a = records[i]
                match = controls.pop((*index, a.symbol))
                if match.qty == a.base_qty:
                    check(a.base_gross, match.gross)
                    check(a.base_net, match.pnl)
                    identical += 1
        for tag in ("fills", "outages", "gross", "cost", "net"):
            key = "qty" if tag == "fills" else tag
            amounts = [getattr(a, r.scenario+"_"+key) for a in records]
            if tag == "fills":
                amounts = [int(x > 0) for x in amounts]
            check(getattr(r, "rank_"+tag), sum(amounts[i] for i in selected))
            check(getattr(r, "draw_"+tag), sum(amounts)*k/len(records))
        marginal = decompose(amounts, ok, k)
        marginal["rank"] = r.rank_net-k*sum(amounts[i] for i in good)/len(good)
        for f, amount in marginal.items():
            check(amount, getattr(r, f+"_effect"))
        check(sum(marginal.values()), r.rank_net-r.draw_net)
    assert not controls
    keys = ["window", "rule", "scenario"]
    summary = report.set_index(keys)
    assert summary.index.is_unique and summary.index.size == daily.groupby(keys).ngroups
    assert set(daily.scenario) == set(CASES)
    paths, test_keys = [], []
    for key, x in daily.groupby(keys):
        window, rule, case = key
        a = summary.loc[key]
        dates = days[days.window.eq(window)].date
        scale = len(dates)*3.
        assert (a.sessions, a.order_days, a.slots, a.choice_days, a.rank_days, a.available, a.candidates) == (
            len(dates), len(x), x.slots.sum(), (x.names > x.slots).sum(),
            (x.qualified > x.slots).sum(), x.names.sum(), x.qualified.sum())
        for col in ("rank_outages", "draw_outages", "rank_fills", "draw_fills"):
            check(x[col].sum(), a[col])
        check(x.rank_net.sum()/scale, a.rank_bp)
        check(x.draw_net.sum()/scale, a.draw_bp)
        check(a.rank_bp-a.draw_bp, a.net_difference_bp)
        check(a.net_difference_bp*len(dates)/len(x), a.order_day_difference_bp)
        for m in ("gross", "cost"):
            check((x["rank_"+m]-x["draw_"+m]).sum()/scale, a[m+"_difference_bp"])
        check(a.net_difference_bp, a.gross_difference_bp-a.cost_difference_bp)
        for f in FACTORS:
            column = "rank_effect_bp" if f == "rank" else f+"_bp"
            if x[f+"_effect"].isna().all():
                assert np.isnan(a[column])
            else:
                check(x[f+"_effect"].sum()/scale, a[column])
        if window == "test":
            t = x.set_index("date")
            diff = (t.rank_net-t.draw_net).reindex(dates, fill_value=0.)/30_000.
            paths.append(diff)
            test_keys.append(key)
        else:
            assert a[["holm", "low_bp", "high_bp", "p"]].isna().all()
    p, ci = resample(np.column_stack(paths), 20)
    np.testing.assert_allclose(summary.loc[test_keys, ["p", "holm", "low_bp", "high_bp"]].values,
                               np.column_stack([p, adjust(p), ci.T]), atol=1e-9, rtol=0.)
    print("Verified", len(tickets), "fixed tickets,", len(daily), "day contrasts,",
          identical, "equal-size receipts and six paired tests")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    verify(cli.parse_args().out)
