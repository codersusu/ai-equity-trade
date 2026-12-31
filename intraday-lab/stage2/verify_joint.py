"""Check every joint pressure path and reconstruct the detailed 30k/10bp costs."""
import argparse
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

HOME = Path(__file__).resolve().parent
SPLITS = ("develop", "validate", "test")
RULES = ("N.up", "N.down", "N.break", "X.sec")
POOLS = ("original", "member", "outside", "thin", "union")
GROUP = ["window", "rule", "pool"]
TRIP = GROUP+["date", "symbol"]


def read(path):
    return pd.read_csv(path, keep_default_na=False, low_memory=False, float_precision="round_trip")


def agree(x, y, tol=1e-6):
    np.testing.assert_allclose(x, y, atol=tol, rtol=2e-8)


def plans(root):
    # Restore the complete order set even when both base and delayed
    # transactions are missing. No inferred fills.
    keys = []
    for w in SPLITS:
        folder = root/("validate" if w != "test" else "test")/w
        for stem in ("trades", "missed"):
            t = read(folder/(stem+".csv.gz")).assign(pool="original")
            assert t.window.eq(w).all()
            keys.append(t[t.rule.isin(RULES)][TRIP])
    for name in ("trades.csv.gz", "missed.csv"):
        t = read(root/"test"/("rerank_"+name))
        keys.append(t[t.window.isin(SPLITS)][TRIP])
    return pd.concat(keys, ignore_index=True).set_index(TRIP, verify_integrity=True).sort_index()


def cents(values):
    return np.ceil(100*values-1e-9)/100


def costs(t):
    assert set(t.reason) <= {"size", "missing_entry", "thin", "budget", "filled"}
    assert t.qty.gt(0).equals(t.reason.eq("filled"))
    assert t.intended.ge(t.requested).all() and t.requested.ge(t.qty).all()
    assert t.capped.eq(t.intended.gt(t.requested)).all()
    assert t.reduced.eq(t.qty.gt(0) & t.qty.lt(t.requested)).all()
    assert t.reason.eq("size").equals(t.requested.eq(0))
    assert t.loc[t.qty.eq(0), ["reduced", "over_exit", "outage", "gross", "commission", "regulatory",
                              "friction", "surcharge", "failure", "pnl"]].eq(0).all().all()
    done = t[t.qty.gt(0)]
    # For q shares, the published total of the two leg costs is
    # (entry notional + exit notional) * 0.001.
    start = (done.friction*1000-done.gross)/2
    end = start+done.gross
    assert start.gt(0).all() and end.gt(0).all()
    agree(done.surcharge, end*done.over_exit/1000)
    agree(done.failure, end*done.outage/200)
    buy = start*1.001
    sell = end*.999-done.surcharge-done.failure
    tickets = (done.qty/200).clip(lower=1)
    broker = cents(np.minimum(tickets, buy/100))+cents(np.minimum(tickets, sell/100))
    levies = 2*cents(done.qty*.000003)+cents(sell*.0000206)+cents((done.qty*.000195).clip(upper=9.79))
    agree(broker, done.commission)
    agree(levies, done.regulatory)
    agree(sell-buy-broker-levies, done.pnl)


def verify(root=HOME/"results"):
    dest = root/"test"
    ledger = read(dest/"joint_orders.csv.gz")
    paths = read(dest/"joint_daily.csv.gz").set_index("date", verify_integrity=True)
    stats = read(dest/"joint_summary.csv").set_index(GROUP+["capital", "side_bp"], verify_integrity=True)
    pd.testing.assert_index_equal(plans(root).index, ledger.set_index(TRIP, verify_integrity=True).sort_index().index)
    assert len(stats) == 720 and paths.shape == (2827, 241) and paths.index.is_monotonic_increasing
    assert set(paths.columns) == {"window"} | {f"{r}/{p}/{c}/{bp}" for r, p, c, bp in product(
        RULES, POOLS, (3000, 10000, 30000, 100000), (10, 15, 40))}
    costs(ledger)
    groups = dict(tuple(ledger.groupby(GROUP)))
    for w in SPLITS:
        original = root/("test" if w == "test" else "validate")/w/"daily.csv.gz"
        frame = paths[paths.window.eq(w)]
        assert list(read(original).date) == list(frame.index)
        for rule, pool in product(RULES, POOLS):
            trades = groups.get((w, rule, pool), ledger.iloc[:0])
            assert trades.groupby("date").size().le(3).all()
            for cash, bps in product([3000, 10000, 30000, 100000], [10, 15, 40]):
                s = stats.loc[w, rule, pool, cash, bps]
                assert s.plans == len(trades) == s.missed+s.trades
                assert s.plans >= s.capped >= 0 and s.trades >= s.reduced >= 0
                assert s.trades >= s.high_exit >= 0 and s.trades >= s.unresolved >= 0
                assert s.missed >= s.no_volume >= 0 and s.requested >= s.bought >= s.trades >= s.active
                series = frame[f"{rule}/{pool}/{cash}/{bps}"]
                a = series.to_numpy()
                assert np.isfinite(a).all() and (a > -1).all()
                level = np.r_[cash, cash*np.cumprod(1+a)]
                dd = (level/np.maximum.accumulate(level)-1).min()
                ex = np.prod(1+series.drop(series.nlargest(5).index).to_numpy())-1
                agree([s.total_pct, s.max_dd_pct, s.ex_five_pct, s.net_usd],
                      [100*(level[-1]/cash-1), 100*dd, 100*ex, level[-1]-cash])
                agree(s.gross_usd, s.net_usd+s.commission_usd+s.regulatory_usd+s.friction_usd+
                      s.surcharge_usd+s.failure_usd)
                if (cash, bps) == (30000, 10):
                    active = trades[trades.qty.gt(0)]
                    assert s.trades == len(active) and s.active == active.date.nunique()
                    assert s.requested == trades.requested.sum() and s.bought == active.qty.sum()
                    assert s.capped == trades.capped.sum() and s.reduced == active.reduced.sum()
                    assert s.high_exit == active.over_exit.sum() and s.unresolved == active.outage.sum()
                    assert s.no_volume == trades.reason.eq("thin").sum()
                    for field in ("gross", "commission", "regulatory", "friction", "surcharge", "failure"):
                        agree(s[field+"_usd"], trades[field].sum())
                    pnl = trades.groupby("date").pnl.sum().reindex(frame.index, fill_value=0)
                    agree(np.diff(level), pnl)
    print("Verified 720 joint paths and detailed fees and order states for", len(ledger), "decisions")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
