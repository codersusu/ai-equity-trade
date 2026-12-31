"""Independent check of ranking, bar-grid and execution-clock differences."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from verify_extra import HOME, agree, read

LABEL = ["window", "signal", "execution", "rule", "pool"]
KEY = ["date", "symbol"]
SCENARIOS = ["base", "stress", "stress_late", "stock15"]
POOLS = ["original", "member", "outside", "thin", "union"]
RULES = ["N.up", "N.down", "N.break", "X.sec"]


def inputs():
    source = read(HOME/"hf_inputs.csv").set_index("file")
    one = read(HOME/"minute_audit.csv").set_index("month")
    five = read(HOME/"resolution_inputs.csv").set_index("month")
    assert len(five) == 40 and five.index.equals(one.index[-40:])
    assert list(five.sha256) == [source.at["finn-"+m+".parquet", "sha256"] for m in five.index]
    for k in ("raw", "rth_and_1600", "valid_rth", "exact_duplicates", "conflicting_keys",
              "invalid", "after_only"):
        assert five[k].equals(one.loc[five.index, k])
    assert five.history.eq(one.loc[five.index, "daily"]).all()
    assert five.buckets.le(five.valid_rth).all() and (five.buckets*5 >= five.valid_rth).all()
    assert (five.buckets <= 78*five.history).all() and (five.paired <= five.orders).all()
    for path in ["history", "orders"]:
        assert five[path+"_sha256"].str.fullmatch("[0-9a-f]{64}").all()
    assert five.paired.gt(0).all() and five.samples.gt(0).all()


def candidates(frame, clocks):
    assert not frame.duplicated(["window", "signal", "rule", *KEY]).any()
    assert frame.band.isin(["regular", "low"]).all() and frame.cik.gt(0).all()
    assert not frame.duplicated(["window", "signal", "rule", "date", "position"]).any()
    y = frame.sort_values(["window", "signal", "rule", "date", "position"])
    agree(y.position, y.groupby(["window", "signal", "rule", "date"]).cumcount()+1)
    # The independent capacity audit included observations without L.
    # Remove those and compare the entire remaining ordering.
    original = clocks[(clocks.band != "unknown") & clocks.window.isin(["test", "summer", "later"])]
    original = original.sort_values(["window", "rule", "date", "position"])
    same = y[(y.window.eq("test") & y.signal.eq(1)) | ~y.window.eq("test")]
    cols = ["window", "rule", *KEY, "band", "room"]
    assert original[cols].reset_index(drop=True).equals(same[cols].reset_index(drop=True))
    choices = {}
    for (w, sig, name), group in y.groupby(["window", "signal", "rule"]):
        large = group.band.eq("regular")
        for p, mask in zip(POOLS, [large, large & group.member, large & ~group.member,
                                  ~large, group.position.ge(1)], strict=True):
            part = group[mask]
            choices[(w, sig, name, p)] = part[part.groupby("date").cumcount().lt(3)].set_index(KEY).sort_index()
    return choices


def check(series, stats, t, selected):
    assert set(stats.index) == set(SCENARIOS) and stats.index.is_unique
    assert (stats.days == len(series)).all() and stats.signals.eq(len(selected)).all()
    assert stats.trades.add(stats.missed).eq(len(selected)).all()
    assert stats.room.eq(selected.room.sum()).all()
    for case in SCENARIOS:
        row = stats.loc[case]
        x = series[case]
        assert x.notna().all()
        wealth = np.r_[1., np.cumprod(1.+x.to_numpy())]
        total = (wealth[-1]-1)*100
        exc = (np.prod(1.+np.sort(x.to_numpy())[:-5])-1)*100
        dd = (wealth/np.maximum.accumulate(wealth)-1.).min()*100
        agree([total, exc, dd, 300*total, row.gross_usd-row.costs_usd],
              [row.total_pct, row.ex_five_pct, row.max_dd_pct, row.net_usd, row.net_usd])
    assert len(t) == len(selected)
    r = stats.loc["base"]
    if t.empty:
        assert r.trades == 0 and not series.to_numpy().any()
        return
    q = t.set_index(KEY).sort_index()
    assert q.index.equals(selected.index)
    for k in ["cik", "member", "band", "position", "room"]:
        assert q[k].eq(selected[k]).all()
    assert t.reason.eq("filled").equals(t.qty.gt(0))
    ok = t[t.qty.gt(0)]
    assert r.trades == len(ok) and r.issuers == ok.cik.nunique()
    assert r.active == ok.date.nunique() and r.unresolved == ok.outage.sum()
    agree([t.gross.sum(), t.costs.sum(), t.pnl.sum()], [r.gross_usd, r.costs_usd, r.net_usd])
    pnl = t.groupby("date").pnl.sum().reindex(series.index, fill_value=0)
    start = pnl.cumsum().shift(1, fill_value=0)+30000.
    agree(pnl/start, series.base, 1e-10)
    contributions = t.pnl/start.loc[t.date].to_numpy()
    by_cik = contributions.groupby(t.cik).sum()
    lead = by_cik.idxmax() if by_cik.max() > 0 else 0
    assert r.lead_cik == lead
    reduced = t[~t.cik.eq(lead)].groupby("date").pnl.sum()
    result = (1+reduced.reindex(start.index, fill_value=0)/start).prod()-1
    agree(result*100., r.ex_cik_pct)


def verify(root):
    if not __debug__:
        raise RuntimeError("Run without -O")
    inputs()
    dest = root/"test"
    grid, orders, ranking, daily = (read(dest/("resolution_"+file)) for file in (
        "summary.csv", "orders.csv.gz", "candidates.csv.gz", "daily.csv.gz"))
    assert grid.shape[0] == 480 and not grid.duplicated([*LABEL, "scenario"]).any()
    assert len(daily) == 813+43+79 and daily.date.is_unique
    assert not orders.duplicated([*LABEL, *KEY]).any()
    agree(orders.gross-orders.costs, orders.pnl)
    assert orders.qty.ge(0).all() and orders.outage.le(1).all()
    choices = candidates(ranking, read(dest/"capacity_candidates.csv.gz"))
    control = read(dest/"capacity_daily.csv.gz").set_index("date")
    rerank = read(dest/"rerank_daily.csv.gz").set_index("date")
    logs = dict(list(orders.groupby(LABEL)))
    assert not set(logs)-set(grid.groupby(LABEL).groups)
    passed = 0
    for (w, sig, clock, name, pool), rows in grid.groupby(LABEL):
        assert name in RULES and pool in POOLS
        assert w in ("test", "summer", "later") and sig in (1, 5) and clock in (1, 5)
        assert w == "test" or sig == clock == 5
        selected = choices[w, sig, name, pool]
        other = choices[w, 1, name, pool] if w == "test" else choices[w, 5, name, "original"]
        assert rows.common.eq(len(selected.index.intersection(other.index))).all()
        assert rows.comparator.eq(len(other)).all()
        t = logs.get((w, sig, clock, name, pool), orders.iloc[0:0])
        path = daily[daily.window.eq(w)].set_index("date")
        prefix = f"{sig}/{clock}/{name}/{pool}/"
        series = path[[prefix+k for k in SCENARIOS]].copy()
        series.columns = SCENARIOS
        check(series, rows.set_index("scenario"), t, selected)
        if sig == clock == 1 or (w != "test" and pool == "original"):
            original = control if pool == "original" else rerank
            for case in SCENARIOS:
                agree(original.loc[series.index, f"{name}/{pool}/{case}"], series[case], 1e-12)
                passed += 1
    assert passed == 112
    for c in daily.columns.difference(["date", "window"]):
        omit = (daily.window != "test") & (not c.startswith("5/5/"))
        assert omit.equals(daily[c].isna())
    print("Paired resolution checks:", passed, "reference paths,", len(grid),
          "return paths,", len(orders), "orders and", len(ranking), "candidate records")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
