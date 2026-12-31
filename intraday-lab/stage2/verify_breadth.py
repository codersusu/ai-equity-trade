"""Reconcile ETF opportunity accounting without using the simulation or market inputs."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from verify_extra import HOME, agree, read
from verify_stage import adjust, resample

RANK = ("B.3", "B.39", "B.liquid", "B.all")
COLS = ["filled", "missing", "size", "budget", "unresolved", "gross_bp", "cost_bp", "net_bp"]


def verify(root):
    if not __debug__:
        raise RuntimeError("Run without -O")
    folder = root/"test"
    days = read(folder/"rolling_daily.csv.gz").set_index("date").window
    signals = read(folder/"rolling_clocks.csv.gz")
    dates = signals[signals.rule.eq("B.3")].date.sort_values().tolist()
    d = read(folder/"breadth_daily.csv.gz")
    m = read(folder/"breadth_summary.csv").set_index(["window", "tier", "rule"])
    p = read(folder/"breadth_pairs.csv").set_index(["window", "tier", "pair"])
    y = read(folder/"breadth_years.csv").set_index(["window", "tier", "pair", "year"])
    t = read(folder/"breadth_inference.csv")
    assert len(d) == len(dates)*33 and len(dates) == len(set(dates))
    assert not d.duplicated(["date", "tier", "rule"]).any()
    assert len(m) == 99 and len(p) == 90 and len(y) == 360 and len(t) == 10
    assert y.index.is_unique and p.index.is_unique and m.index.is_unique
    assert len(days) == 2827 and days.index.is_unique
    assert set(d.tier) == {"normal", "flat3", "flat8"}
    assert set(d.rule) == {*RANK, *[n+".random" for n in RANK], "draw9", "draw27", "draw36"}
    assert set(d.date) == set(dates) and d[COLS].notna().all().all()
    assert d.rule.isin(RANK).equals(d.selected.notna())
    agree(1., d[COLS[:4]].sum(axis=1), 1e-12)
    assert d[COLS[:5]].ge(0.).all().all() and (d.unresolved <= d.filled+1e-13).all()
    assert (d.cost_bp >= -1e-12).all()
    agree(d.gross_bp-d.cost_bp, d.net_bp, 1e-8)
    amount = read(folder/"rolling_universe.csv").set_index("month").eligible
    agree(d.date.str[:7].map(amount), d.alternatives)
    expected = []
    for window in days.unique():
        base = root/("validate" if window != "test" else "test")/window
        expected.extend([read(base/f)[["date", "rule", "symbol"]]
                         for f in ("trades.csv.gz", "missed.csv.gz")])
    expected.extend([read(folder/f)[["date", "rule", "symbol"]]
                     for f in ("rolling_trades.csv.gz", "rolling_missed.csv")])
    ref = pd.concat(expected, ignore_index=True)
    ref = ref[ref.rule.isin(RANK)].set_index(["date", "rule"]).sort_index().symbol
    for _, ranked in d[d.rule.isin(RANK)].groupby("tier"):
        assert ref.equals(ranked.set_index(["date", "rule"]).sort_index().selected)
    anchors = read(folder/"size_daily.csv.gz").set_index("date")
    assert anchors.index.equals(days.index)
    realized = d[d.tier.eq("normal")].pivot(index="date", columns="rule", values="net_bp")
    agree(anchors[["B.list.3", "B.list.39"]]*1e4,
          realized[list(RANK[:2])].reindex(days.index, fill_value=0.), 1e-8)
    d["window"] = d.date.map(days)
    pairs = [("draw9", "B.3"), ("draw27", "B.3"), ("draw36", "B.3"), ("B.all", "draw36"),
             ("B.liquid", "draw36"), ("B.39", "draw36")]+[(k, k+".random") for k in RANK]
    for (window, tier), orders in d.groupby(["window", "tier"]):
        keys = days.index[days.eq(window)]
        for label, rows in orders.groupby("rule"):
            stat = m.loc[window, tier, label]
            assert stat.days == len(keys) and stat.signals == len(rows)
            agree(rows[COLS].mean(), stat[["signal_"+c for c in COLS]], 1e-9)
            agree(rows[COLS[-3:]].sum()/len(keys), stat[["day_"+c for c in COLS[-3:]]], 1e-9)
        actual = orders.pivot(index="date", columns="rule", values="net_bp")
        assert not actual.isna().any().any()
        net = actual.reindex(keys, fill_value=0.)
        all_pairs = {}
        for a, b in pairs:
            k = a+" vs "+b
            v = net[a]-net[b]
            all_pairs[k] = v/1e4
            skip = []
            for year, q in v.groupby(keys.str[:4]):
                stat = y.loc[window, tier, k, int(year)]
                leave = v.drop(q.index).mean()
                skip.append(leave)
                assert stat.days == len(q) and stat.signals == actual.index.str.startswith(year).sum()
                agree([stat.day_bp, stat.ex_year_bp], [q.mean(), leave])
            head = p.loc[window, tier, k]
            assert head.days == len(v) and head.signals == len(actual)
            agree([head.signal_bp, head.day_bp, head.ex_year_low_bp, head.ex_year_high_bp],
                  [v.sum()/len(actual), v.mean(), min(skip), max(skip)])
        if window == "test" and tier == "normal":
            assert set(t.rule) == set(all_pairs) and t.days.eq(len(keys)).all()
            sample = np.column_stack([all_pairs[k] for k in t.rule])
            agree(t.daily_bp, sample.mean(0)*1e4)
            for span, col in ((20, "p"), (5, "p5"), (60, "p60")):
                val, band = resample(sample, span)
                agree(t[col], val, 1e-10)
                agree(t[col+"_holm"], adjust(val))
                if span == 20:
                    agree(t[["low_bp", "high_bp"]], band.T)
    print("Verified", len(d), "conditional outcomes, both historical anchors and ten paired tests")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
