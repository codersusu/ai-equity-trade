"""Verify published turnover group changes without running the trading engine."""
import argparse
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

HOME = Path(__file__).resolve().parent
KEYS = ["date", "symbol"]
RULES = ["N.up", "N.down", "N.break", "X.sec"]
POOLS = {"original": "regular", "thin": "low"}
SOURCES = {"minute": "band", "daily": "replacement"}
CASES = ["base", "stress", "stress_late", "partial"]
WINDOWS = ["develop", "validate", "test"]


def read(path):
    return pd.read_csv(path, keep_default_na=False, low_memory=False, float_precision="round_trip")


def agree(x, y):
    np.testing.assert_allclose(x, y, atol=1e-6, rtol=2e-8)


def compare_labels(folder):
    t = read(folder/"capacity_candidates.csv.gz")
    t = t[t.window.isin(WINDOWS)]
    bands = read(folder/"dollar_labels.csv.gz")
    assert len(bands) == len(t[KEYS].drop_duplicates()) and not bands.duplicated(KEYS).any()
    for c, ref in [("minute_count", "band"), ("daily_count", "daily_band"),
                   ("shared", "same_minute"), ("shared", "same_daily")]:
        assert bands[c].between(0, 20).all() and bands[c].lt(16).equals(bands[ref].eq("unknown"))
        assert bands[ref].isin(["unknown", "low", "regular"]).all()
    assert bands.shared.ge(bands.minute_count+bands.daily_count-20).all()
    assert bands.shared.le(bands[["minute_count", "daily_count"]].min(axis=1)).all()
    for name, ref in [("minute_count", "band"), ("daily_count", "daily_band")]:
        same = bands.shared.eq(bands[name])
        prior = bands.loc[same, ref]
        other = bands.loc[same, "same_"+name.split("_")[0]]
        assert prior.equals(other)
    changed = bands.band.ne("unknown") & bands.daily_band.ne("unknown")
    assert bands.replacement.equals(bands.daily_band.where(changed, bands.band))
    q = t.merge(bands, on=KEYS+["band"], how="left", validate="m:1")
    assert q.replacement.notna().all()
    index = ["window", "rule", "band", "daily_band", "same_minute", "same_daily"]
    categories = read(folder/"dollar_matrix.csv").set_index(index, verify_integrity=True).sort_index()
    pd.testing.assert_series_equal(categories.candidates, q.groupby(index).size().rename("candidates"))
    return q


def scheduled(x, label, name):
    flags = x[name].eq(label)
    t = x[flags].sort_values(["date", "position"])
    t = t[t.groupby("date").cumcount().lt(3)]
    refs = t.set_index(KEYS, verify_integrity=True)
    return refs.sort_index()


def attribution(current, checks):
    codes = current.daily_band.where(current.daily_band.ne("unknown"), "unavailable")
    m = current.qty.gt(0)
    for reason, mask in [("unavailable", codes.eq("unavailable")), ("same", codes.eq(current.band)),
                         ("changed", codes.ne("unavailable") & codes.ne(current.band))]:
        part = current[m & mask]
        entry = checks.loc[reason]
        assert entry.trades == len(part) and entry.shares == part.qty.sum()
        agree(entry.net_usd, part.pnl.sum())


def controls(source, root, w):
    if source == "original":
        folder = root/("test" if w == "test" else "validate")/w
        path = read(folder/"daily.csv.gz")
        main = read(folder/"trades.csv.gz")
        miss = read(folder/"missed.csv.gz")
    else:
        def subset(name):
            t = read(root/"test"/("rerank_"+name))
            return t[t.window.eq(w) & t.pool.eq(source)] if "pool" in t else t[t.window.eq(w)]
        path = subset("daily.csv.gz")
        main = subset("trades.csv.gz")
        miss = subset("missed.csv")
    keys = ["rule", *KEYS]
    book = pd.concat([main[keys+["qty", "pnl"]].assign(reason="filled"),
                      miss[keys+["reason"]].assign(qty=0, pnl=0.)])
    return path.set_index("date", verify_integrity=True), book[book.rule.isin(RULES)]


def verify(root=HOME/"results"):
    folder = root/"test"
    q = compare_labels(folder)
    tags = ["window", "rule", "pool", "source"]
    summary = read(folder/"dollar_summary.csv").set_index(tags+["scenario"], verify_integrity=True)
    shares = read(folder/"dollar_shares.csv").set_index(tags[:3]+["evidence"], verify_integrity=True)
    orders = read(folder/"dollar_orders.csv.gz")
    daily = read(folder/"dollar_daily.csv.gz").set_index("date", verify_integrity=True)
    assert len(summary) == 192 and len(shares) == 72
    assert len(daily) == 2827 and daily.index.is_monotonic_increasing
    assert len(orders) == summary.xs("base", level="scenario").signals.sum()
    for w, p in product(WINDOWS, POOLS):
        ref, fixed = controls(p, root, w)
        panel = daily[daily.window.eq(w)]
        pd.testing.assert_index_equal(ref.index, panel.index)
        for rule in RULES:
            t = q[q.rule.eq(rule) & q.window.eq(w)]
            ledger = orders[orders.rule.eq(rule) & orders.pool.eq(p) & orders.window.eq(w)]
            previous = scheduled(t, POOLS[p], "band")
            for source, field in SOURCES.items():
                selected = scheduled(t, POOLS[p], field)
                subset = ledger[ledger.source.eq(source)].set_index(KEYS, verify_integrity=True).sort_index()
                assert list(subset.index) == list(selected.index)
                for label in ["band", "daily_band", "position"]:
                    assert subset[label].tolist() == selected[label].tolist()
                dates = subset.reset_index()
                if source == "minute":
                    initial = fixed[fixed.rule.eq(rule)].set_index(KEYS, verify_integrity=True).sort_index()
                    assert list(subset.index) == list(initial.index)
                    assert subset.reason.tolist() == initial.reason.tolist()
                    agree(subset[["qty", "pnl"]], initial[["qty", "pnl"]])
                    evidence = shares.xs((w, rule, p), level=tags[:3])
                    attribution(subset, evidence)
                for case in CASES:
                    x = summary.loc[w, rule, p, source, case]
                    assert x.signals == len(selected) == x.missed+x.trades
                    assert x.common == len(set(previous.index) & set(selected.index))
                    path = panel[f"{rule}/{p}/{source}/{case}"]
                    drop = np.sort(path.to_numpy())[:-5]
                    pct = (np.prod(1+path.to_numpy())-1)*100
                    agree([x.total_pct, x.net_usd, x.ex_five_pct],
                          [pct, pct*300, (np.prod(1+drop)-1)*100])
                    if source == "minute":
                        code = rule if p == "original" else rule+"/thin"
                        agree(path, ref[code+"/"+case])
                    if case == "base":
                        fills = dates[dates.qty.gt(0)]
                        assert x.trades == len(fills) and x.active == fills.date.nunique()
                        assert x.unresolved == fills.outage.sum()
                        daily_pnl = dates.groupby("date").pnl.sum().reindex(panel.index, fill_value=0)
                        start = 30000+daily_pnl.cumsum().shift(1, fill_value=0)
                        agree(path, daily_pnl/start)
                        agree(fills.gross-fills.costs, fills.pnl)
    print("Verified", len(q), "candidates, 192 daily histories and", len(orders), "baseline plans")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
