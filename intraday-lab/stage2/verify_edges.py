"""Replay ranking, fills, group counts and returns using only release files."""
import argparse
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

from verify_extra import HOME, agree, read
from verify_pools import source


def selects(x, label):
    # Rebuild a signed gap for each rule. Lexical tie precedes group rank.
    sign = np.where(x.rule.eq("N.down"), -1., 1.)
    distance = x.gap.mul(sign)
    lower = {"lo1": .01, "lo3": .03}.get(label, .02)
    upper = {"hi15": .15, "hi25": .25}.get(label, .20)
    multiple = {"vol1.5": 1.5, "vol2.5": 2.5}.get(label, 2.)
    momentum = {"drift-25": -.0025, "drift25": .0025}.get(label, 0.)
    ok = (distance.ge(lower) & distance.le(upper) & x.rv.ge(multiple) & x.early.gt(momentum))
    order = x.loc[ok].sort_values("symbol")
    eligible = order.groupby("date").rv.rank(method="first", ascending=False) <= 3
    return order.loc[eligible].set_index(["date", "symbol"]).sort_index()


def references(root, w):
    if w not in ("summer", "later"):
        return source(root, w)
    out = root/"test"
    y = read(out/f"{w}_daily.csv.gz")
    y["id"] = y.rule+"/"+y.scenario
    y["date"] = pd.to_datetime(y.date)
    trades = read(out/f"{w}_trades.csv.gz")
    missed = read(out/f"{w}_missed.csv")
    return (y.pivot(index="date", columns="id", values="ret"),
            trades[trades.scenario.eq("base")], missed[missed.scenario.eq("base")])


def verify(root):
    def load(name, ext="csv.gz"):
        return read(root/"test"/f"edges_{name}.{ext}")
    candidates, log, daily, stats = load("candidates"), load("orders"), load("daily"), load("summary", "csv")
    fields = ["window", "rule", "change", "scenario"]
    ids = ["date", "symbol"]
    windows = ["earlier", "develop", "validate", "test", "summer", "later"]
    rules = ["N.up", "N.down"]
    settings = "original lo1 lo3 hi15 hi25 vol1.5 vol2.5 drift-25 drift25".split()
    cases = ["base", "stress", "stress_late"]
    expected = set(product(windows, rules, settings, cases))
    assert len(stats) == len(expected) == 324 and set(map(tuple, stats[fields].values)) == expected
    assert not candidates.duplicated(ids).any() and not daily.date.duplicated().any()
    assert not log.duplicated([*fields, *ids]).any()
    assert log.reason.isin(["size", "missing_entry", "budget", "filled"]).all()
    assert (log.qty.gt(0) == log.reason.eq("filled")).all()
    assert log.qty.ge(0).all() and log.outage.isin([0, 1]).all() and log.costs.ge(0).all()
    assert (log.loc[log.qty.eq(0), ["gross", "pnl", "costs", "outage"]] == 0).all().all()
    assert candidates.accession.notna().all() and candidates.gap.abs().between(.01, .25).all()
    assert candidates.rule.eq("N.up").equals(candidates.gap.gt(0))
    assert candidates.rv.ge(1.5).all() and candidates.early.gt(-.0025).all()
    assert all(set(t.window) == set(windows) for t in (candidates, daily))
    assert set(candidates.rule) == set(rules)
    assert daily.shape[1] == 56
    agree(log.gross-log.costs, log.pnl, 1e-8)
    refs = stats.set_index(fields)
    groups = log.groupby(fields)
    assert set(groups.groups) == expected
    for w in windows:
        path = daily[daily.window.eq(w)].set_index("date").drop(columns="window")
        peers, filled, skipped = references(root, w)
        assert pd.DatetimeIndex(path.index).equals(peers.index)
        for name in rules:
            scope = candidates[candidates.window.eq(w) & candidates.rule.eq(name)]
            assert set(scope.date).issubset(path.index)
            original = selects(scope, "original")
            t = filled[filled.rule.eq(name)].set_index(ids)
            m = skipped[skipped.rule.eq(name)].set_index(ids)
            # With no missed orders pandas preserves signal order on union.
            # The independent selection is in canonical date/symbol order.
            assert t.index.is_unique and m.index.is_unique and not len(t.index.intersection(m.index))
            assert t.index.union(m.index).sort_values().equals(original.index)
            assert (t.event == original.loc[t.index, "accession"]).all()
            for variant in settings:
                orders = selects(scope, variant)
                common = len(orders.index.intersection(original.index))
                for case in cases:
                    key = (w, name, variant, case)
                    s = refs.loc[key]
                    block = groups.get_group(key).set_index(ids).sort_index()
                    assert block.index.equals(orders.index) and block.index.is_unique
                    assert (s.common, s.removed, s.added) == (common, len(original)-common, len(orders)-common)
                    ok = block[block.qty.gt(0)]
                    assert (len(orders), len(ok), len(block)-len(ok), block.outage.sum()) == (
                        s.signals, s.trades, s.missed, s.unresolved)
                    assert s.active == ok.index.get_level_values("date").nunique() and len(path) == s.days
                    agree([block.gross.sum(), block.costs.sum(), block.pnl.sum()],
                          [s.gross_usd, s.costs_usd, s.net_usd])
                    proceeds = block.groupby(level="date").pnl.sum().reindex(path.index, fill_value=0.)
                    cash = 30000.+proceeds.cumsum()
                    assert cash.min() > 0
                    gains = proceeds/cash.shift(fill_value=30000.)
                    agree(gains, path[f"{name}/{variant}/{case}"], 2e-12)
                    high = cash.cummax().clip(lower=30000.)
                    ex = np.sort(gains.values)[:-5]
                    value = 100.*np.asarray([cash.iloc[-1]/30000.-1., (cash/high).min()-1., np.prod(1.+ex)-1.])
                    agree(value, [s.total_pct, s.max_dd_pct, s.ex_five_pct])
                    if variant == "original":
                        agree(gains, peers[f"{name}/{case}"], 1e-12)
                        if case == "base":
                            assert ok.index.equals(t.sort_index().index)
                            assert (ok.qty == t.loc[ok.index, "qty"]).all()
                            agree(ok.pnl, t.loc[ok.index, "pnl"])
                            assert (block.loc[m.index, "reason"] == m.reason).all()
    print("Gap thresholds: 324 paths and", len(log), "order records reproduced across 6 windows.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
