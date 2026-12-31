"""Independent offline checks of the issuer breadth diagnostic."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from verify_extra import HOME, agree, read
from verify_stage import FEES, adjust, metrics, resample, returns

NAMES = ["N.up", "N.down", "N.break", "X.sec"]
GROUPS = ["member", "outside", "thin", "union"]
ITEMS = ["date", "symbol"]


def source(root, w):
    if w == "earlier":
        folder = root/"test"
        x = returns(folder, "earlier_daily.csv.gz")
        x = x.loc[:, x.columns.str.contains("/0/")]
        x.columns = x.columns.str.replace("/0/", "/", regex=False)
        t, m = read(folder/"earlier_trades.csv.gz"), read(folder/"earlier_missed.csv")
        return x, t[t.lag.eq(0)], m[m.lag.eq(0)]
    folder = root/("test" if w == "test" else "validate")/w
    return returns(folder), read(folder/"trades.csv.gz"), read(folder/"missed.csv.gz")


def check_frames(root, w, paths, grid, t, m, controls, rank, effects):
    y, before, missed = source(root, w)
    assert y.index.equals(paths.index) and paths.shape[1] == len(grid) == 192
    assert len(controls) == 5 and controls.scenarios.eq(12).all()
    assert len(effects) == 16 and not effects.duplicated(["rule", "pool"]).any()
    grid.index = grid.rule+"/"+grid.pool+"/"+grid.scenario
    metrics(paths, grid)
    calls = {}
    for c in controls.itertuples():
        assert c.days == len(y) and c.filled == before.rule.eq(c.rule).sum()
        assert c.missed == missed.rule.eq(c.rule).sum()
    assert set(controls.rule) == {*NAMES, "X.ex"}
    for k in y.columns:
        if k.startswith("X.ex/"):
            agree(y[k], paths[k.replace("X.ex/", "X.sec/outside/")], 1e-12)

    for name in NAMES:
        previous = before[before.rule.eq(name)].set_index(ITEMS)
        plans = previous.index.union(missed[missed.rule.eq(name)].set_index(ITEMS).index)
        base = y[name+"/base"]
        for pool in GROUPS:
            tag = f"{name}/{pool}"
            r = paths[tag+"/base"]
            summary = grid.loc[tag+"/base"]
            calls[tag] = r
            calls[tag+"/difference"] = r-base
            def take(frame):
                return frame[frame.rule.eq(name) & frame.pool.eq(pool)]
            filled, failed = take(t), take(m)
            assert len(filled) == summary.trades and len(failed) == summary.missed
            assert filled.date.nunique() == summary.active and filled.outage.sum() == summary.unresolved
            keys = ITEMS+["cik", "member", "thin", "also_original"]
            rows = pd.concat([filled[keys], failed[keys]], ignore_index=True)
            assert not rows.duplicated(ITEMS).any() and rows.groupby("date").size().le(3).all()
            assert rows.cik.gt(0).all() and rows.member.isin([0, 1]).all() and rows.thin.isin([0, 1]).all()
            assert filled.event.notna().eq(name.startswith("N.")).all()
            assert rows.set_index(ITEMS).index.isin(plans).astype(int).tolist() == rows.also_original.to_list()
            if pool in ("member", "outside"):
                assert rows.thin.eq(0).all() and rows.member.eq(int(pool == "member")).all()
            elif pool == "thin":
                assert rows.thin.eq(1).all() and rows.also_original.eq(0).all()
            else:
                assert (rows.thin+rows.also_original).eq(1).all()
            cash = (1+r).cumprod().shift(1, fill_value=1.)*30000
            pnl = filled.groupby("date").pnl.sum()
            pnl.index = pd.DatetimeIndex(pnl.index)
            agree(pnl.reindex(r.index, fill_value=0.), cash*r, 1e-5)
            agree(filled.contribution*cash.loc[pd.to_datetime(filled.date)].values, filled.pnl, 1e-5)
            by = rows.groupby(rows.date.str[:7]).agg(orders=("symbol", "size"), issuers=("cik", "nunique"),
                          active=("date", "nunique"), also_original=("also_original", "sum"))
            count = take(rank).set_index("month")
            for col in by:
                agree(by[col].reindex(count.index, fill_value=0), count[col])
            change = take(effects).iloc[0]
            exposures = pd.concat([previous.contribution, filled.set_index(ITEMS).contribution],
                                  axis=1, keys=["old", "new"])
            both = exposures.dropna()
            gained = exposures[exposures.old.isna()]
            lost = exposures[exposures.new.isna()]
            assert (len(both), len(gained), len(lost)) == (change.paired, change.gained, change.lost)
            scaled = np.array([(both.new-both.old).sum(), gained.new.sum(), -lost.old.sum(),
                               (r-base).sum()])*10000./len(y)
            agree(scaled, [change.resized_bp, change.new_bp, change.removed_bp, change.difference_bp])
    return pd.DataFrame(calls)


def verify(root):
    if not __debug__:
        raise RuntimeError("Run without -O")
    folder = root/"test"
    controls, rank, effects, charts, grid, t, m, tests = [
        read(folder/("rerank_"+file)) for file in ("controls.csv", "months.csv.gz", "attribution.csv",
              "daily.csv.gz", "summary.csv", "trades.csv.gz", "missed.csv", "inference.csv")]
    assert len(rank) == 171*20 and not rank.duplicated(["rule", "month", "pool"]).any()
    assert rank.orders.le(rank.candidates).all() and rank.candidates.le(rank.eligible).all()
    assert rank.active.le(rank.orders).all() and rank.orders.le(3*rank.active).all()
    z = rank.set_index(["rule", "month", "pool"])
    for col in ["eligible", "candidates"]:
        count = z[col].unstack()
        agree(count.original, count.member+count.outside)
        agree(count.union, count.original+count.thin)
    assert t.qty.gt(0).all() and t.requested.eq(t.qty).all()
    assert t.entry_min.eq(16).all() and t.exit_min.between(385, 390).all()
    assert t.outage.eq(t.exit_min.eq(390).astype(int)).all()
    agree(t.gross-t[FEES].sum(axis=1), t.pnl)
    agree(t.slip, t.spread)
    assert len(t) == grid.loc[grid.scenario.eq("base"), "trades"].sum()
    assert len(m) == grid.loc[grid.scenario.eq("base"), "missed"].sum()
    assert len(tests) == 64 and len(grid) == 768 and len(controls) == 20
    assert len(charts) == charts.date.nunique()
    for w in ["earlier", "develop", "validate", "test"]:
        def sample(tab):
            return tab[tab.window.eq(w)]
        paths = sample(charts).drop(columns="window").set_index("date")
        months = set(paths.index.str[:7])
        paths.index = pd.DatetimeIndex(paths.index)
        fresh = check_frames(root, w, paths, sample(grid), sample(t), sample(m), sample(controls),
                             rank[rank.month.isin(months)], sample(effects))
        if w in ("earlier", "test"):
            runs = sample(tests).set_index("rule")
            assert set(runs.index) == set(fresh.columns) and runs.index.is_unique and len(runs) == 32
            data = fresh[runs.index].to_numpy()
            agree(runs.daily_bp, data.mean(axis=0)*1e4)
            for block, p in ((20, "p"), (5, "p5"), (60, "p60")):
                observed, interval = resample(data, block)
                agree(runs[p], observed, 1e-10)
                agree(runs[p+"_holm"], adjust(observed))
                if block == 20:
                    agree(interval.T, runs[["low_bp", "high_bp"]])
        print("Issuer pool replay, paired differences and accounting verified", w, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
