"""Verify the additional opening roster from ranked candidates and share ledgers."""
import argparse
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

from verify_edges import references
from verify_extra import HOME, agree, read
from verify_stage import adjust, resample


def verify(root):
    if not __debug__:
        raise RuntimeError("Run without -O")
    def get(file):
        return read(root/"test"/("capacity_"+file))
    stats, tape = get("summary.csv"), get("daily.csv.gz")
    ranked, orders = get("candidates.csv.gz"), get("orders.csv.gz")
    tests = get("inference.csv")
    windows = ["earlier", "develop", "validate", "test", "summer", "later"]
    names = ["N.up", "N.down", "N.break", "X.sec"]
    rosters = ["original", "opening", "capacity", "combined"]
    fixed = ["base", "stress", "stress_late", "stock15"]
    ids = ["date", "symbol"]
    parts = ["window", "rule"]
    key = parts+["pool"]
    index = key+["scenario"]
    assert set(ranked.window) == set(tape.window) == set(windows)
    assert set(tests.window) == {"earlier", "test"} and len(tests) == 48
    assert len(stats) == 448 and not stats.duplicated(index).any()
    assert tape.date.is_unique and len(tape) == 3581+43+79
    assert ranked.band.isin(["regular", "low", "unknown"]).all()
    assert ranked.room.isin([True, False]).all() and not ranked.duplicated(parts+ids).any()
    assert not orders.duplicated(key+ids).any()
    assert orders.reason.isin(["filled", "size", "missing_entry", "budget"]).all()
    assert orders.reason.eq("filled").equals(orders.qty.gt(0))
    assert orders.qty.ge(0).all() and orders.outage.isin([0, 1]).all()
    assert (orders.loc[orders.qty.eq(0), ["gross", "costs", "pnl", "outage"]] == 0).all().all()
    assert orders.costs.ge(0).all()
    agree(orders.gross-orders.costs, orders.pnl, 1e-8)
    base = stats[stats.scenario.eq("base")]
    assert len(orders) == base.signals.sum()
    assert not ranked.duplicated(parts+["date", "position"]).any()
    ranked = ranked.sort_values(parts+["date", "position"])
    assert (ranked.position == ranked.groupby(parts+["date"]).cumcount()+1).all()
    ref = stats.set_index(index)
    group = orders.groupby(key)
    assert set(group.groups) == set(product(windows, names, rosters))
    for w in windows:
        original, t, m = references(root, w)
        path = tape.loc[tape.window.eq(w)].set_index("date").drop(columns=["window"])
        assert pd.DatetimeIndex(path.index).equals(original.index)
        extra = w not in ("summer", "later")
        cases = fixed+(["partial"] if extra else [])
        assert len(path.columns) == 80
        if not extra:
            assert path.filter(like="/partial").isna().all().all()
        calls = {}
        for name in names:
            previous = t[t.rule.eq(name)].set_index(ids).sort_index()
            failures = m[m.rule.eq(name)].set_index(ids)
            assert previous.index.is_unique and failures.index.is_unique
            assert not len(previous.index.intersection(failures.index))
            plans = previous.index.union(failures.index).sort_values()
            x = ranked[ranked.window.eq(w) & ranked.rule.eq(name)]
            assert set(x.date).issubset(path.index)
            for mode in rosters:
                k = (w, name, mode)
                fits = x
                if mode in ("original", "capacity"):
                    fits = fits[fits.band.eq("regular")]
                if mode in ("capacity", "combined"):
                    fits = fits[fits.room]
                chosen = fits.loc[fits.groupby("date").position.rank() <= 3].set_index(ids).sort_index()
                detail = group.get_group(k).set_index(ids).sort_index()
                assert detail.index.equals(chosen.index)
                for operand in ["room", "position", "band"]:
                    assert detail[operand].equals(chosen[operand])
                row = ref.loc[(*k, "base")]
                deals = detail[detail.qty.gt(0)]
                assert (row.trades, row.active, row.missed) == (len(deals), deals.index.get_level_values("date").nunique(),
                                                             len(detail)-len(deals))
                assert row.unresolved == deals.outage.sum()
                agree([row.net_usd, row.gross_usd, row.costs_usd], [detail.pnl.sum(), detail.gross.sum(), detail.costs.sum()])
                gain = detail.groupby(level="date").pnl.sum().reindex(path.index, fill_value=0.)
                nav = 30000.+gain.cumsum()
                assert nav.gt(0.).all()
                tag = name+"/"+mode
                agree(gain/nav.shift(fill_value=30000.), path[tag+"/base"], 1e-12)
                if mode == "original":
                    assert chosen.index.equals(plans)
                    assert deals.index.equals(previous.index)
                    agree(deals.qty, previous.qty)
                    agree(deals.pnl, previous.pnl)
                    assert (detail.loc[failures.index, "reason"] == failures.reason).all()
                elif w in ("earlier", "test"):
                    calls[tag] = path[tag+"/base"]
                    calls[tag+"/difference"] = calls[tag]-path[name+"/original/base"]
                for case in cases:
                    s = ref.loc[(*k, case)]
                    assert s.days == len(path)
                    assert s.signals == len(detail) == s.trades+s.missed
                    assert s.common == len(chosen.index.intersection(plans))
                    assert s.room == detail.room.sum()
                    for band in ("regular", "low", "unknown"):
                        assert getattr(s, band) == detail.band.eq(band).sum()
                    y = path[tag+"/"+case]
                    assert y.notna().all() and y.gt(-1.).all()
                    if mode == "original":
                        agree(y, original[name+"/"+case], 1e-12)
                    wealth = np.cumprod(np.r_[1., 1.+y.to_numpy()])
                    actual = [100.*(wealth[-1]-1.), 100.*(wealth/np.maximum.accumulate(wealth)-1.).min(),
                              100.*(np.prod(1.+np.sort(y.to_numpy())[:-5])-1.)]
                    agree(actual, [s.total_pct, s.max_dd_pct, s.ex_five_pct])
                    agree([s.net_usd]*2, [s.gross_usd-s.costs_usd, 300*s.total_pct])
        if calls:
            test = tests[tests.window.eq(w)].set_index("rule")
            assert set(calls) == set(test.index) and len(test) == 24
            samples = pd.DataFrame(calls)[test.index].to_numpy()
            agree(samples.mean(axis=0)*1e4, test.daily_bp)
            for block, field in [(20, "p"), (5, "p5"), (60, "p60")]:
                observed, limits = resample(samples, block)
                agree(observed, test[field], 1e-12)
                agree(adjust(observed), test[field+"_holm"], 1e-12)
                if block == 20:
                    agree(limits.T, test[["low_bp", "high_bp"]])
        print("Verified opening selection, account arithmetic and comparisons", w, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
