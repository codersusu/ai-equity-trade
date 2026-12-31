"""Reconcile the published roster search. Optional --tape reads local monthly funds only."""
import argparse
import json
from itertools import combinations
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd

HOME = Path(__file__).resolve().parent
OLD = HOME.parent/"results"
CORE = "replace.IWM-QQQ-SPY"
WINDOWS = ("develop", "validate", "test")
COSTS = ("base", "stress", "stress_late", "cheap")
FUNDS = pd.read_csv(HOME/"etf_inputs.csv").query('group != "reference"').set_index("symbol").group.to_dict()


def same(x, y, limit=1e-8):
    np.testing.assert_allclose(x, y, atol=limit, rtol=2e-10, equal_nan=True)


def pct(ret):
    return 100*((1+ret).prod()-1)


def read(path):
    return pd.read_csv(path, float_precision="round_trip")


def daily(root, w):
    return read(root/("test" if w == "test" else "validate")/w/"daily.csv.gz").set_index("date")


def enumerate_baskets():
    for fam, pool in [("replace", FUNDS), ("add", [s for s in FUNDS if FUNDS[s] != "core"])]:
        for t in combinations(sorted(pool), 3):
            yield fam+"."+"-".join(t)


def check_paths(root, paths):
    expected = list(enumerate_baskets())
    assert len(set(expected)) == 16279 and set(paths.window) == set(WINDOWS)
    choice = read(HOME/"trio_choice.csv")
    assert set(choice.family) == {"replace", "add"} and len(choice) == 2
    selected = read(root/"test/trio_examples.csv.gz")
    names = {CORE, *choice.basket}
    assert set(selected.basket) == names and set(selected.window) == set(WINDOWS)
    assert set(selected.profile) == set(COSTS)
    for window in WINDOWS:
        current = paths.loc[paths.window.eq(window)].set_index("basket")
        assert list(current.index) == expected
        assert current.loc[current.index.str.startswith("add."), "signals"].eq(current.at[CORE, "signals"]).all()
        assert (current.signals >= current.trades).all() and (current.fees_usd > 0).all()
        same((current.gross_usd-current.fees_usd)/300, current.total_pct)
        for case in COSTS:
            prefix = "" if case == "base" else case+"_"
            assert current.signals.eq(current[prefix+"trades"]+current[prefix+"missed"]).all()
            assert current[prefix+"unresolved"].between(0, current[prefix+"trades"]).all()
            assert current[prefix+"ex_five_pct"].le(current[prefix+"total_pct"]+1e-9).all()
        if window == "develop":
            for row in choice.itertuples():
                pool = current.loc[current.index.str.startswith(row.family+".") & current.trades.ge(20)]
                assert pool.sharpe.idxmax() == row.basket
                assert pool.at[row.basket, "trades"] == row.trades and pool.at[row.basket, "signals"] == row.signals
                same([pool.at[row.basket, k] for k in ("sharpe", "total_pct")], [row.sharpe, row.total_pct])
        day = daily(root, window)
        segment = selected.loc[selected.window.eq(window)]
        assert len(segment) == len(day)*len(names)*len(COSTS)
        for name in sorted(names):
            totals = current.loc[name]
            for case in COSTS:
                prefix = "" if case == "base" else case+"_"
                group = segment.loc[segment.basket.eq(name) & segment.profile.eq(case)].set_index("date")
                assert group.index.equals(day.index)
                r = group.ret
                nav = 30_000.+group.pnl.cumsum().shift(1, fill_value=0)
                same(group.pnl/nav, r, 1e-12)
                same(group.gross.fillna(0)-group.fees.fillna(0), group.pnl, 1e-9)
                assert group.fills.eq(group.qty.gt(0)).all()
                assert group.orders.eq(group.symbol.notna()).all()
                assert group.fills.le(group.orders).all()
                assert group.orders.sum() == totals.signals
                assert group.fills.sum() == totals[prefix+"trades"]
                assert group.outage.sum() == totals[prefix+"unresolved"]
                same(pct(r), totals[prefix+"total_pct"])
                same(pct(r.sort_values().iloc[:-5]), totals[prefix+"ex_five_pct"])
                if case == "base":
                    same([r.mean()*1e4, np.sqrt(252)*r.mean()/r.std(), group.gross.sum(), group.fees.sum()],
                         [totals.daily_bp, totals.sharpe, totals.gross_usd, totals.fees_usd])
                if name == CORE:
                    same(r, day["B.3/"+("base" if case == "cheap" else case)], 1e-12)
    print("Roster, costs, development choices and", len(selected), "selected account-days verified")


def check_search(root, paths):
    tests = read(root/"test/trio_tests.csv.gz")
    peaks = read(root/"test/trio_max.csv.gz")
    base = paths.loc[paths.window.eq("test")].set_index("basket").daily_bp.sort_index()
    assert len(tests) == 32557 and not tests.duplicated(["measure", "basket"]).any()
    assert peaks.draw.tolist() == list(range(1, 20001))
    assert peaks.absolute.ge(peaks.maximum.abs()).all() and np.isfinite(peaks).all().all()
    critical = peaks.absolute.quantile(.95)
    assert set(tests.measure) == {"level", "vs_core"}
    for kind, a in tests.groupby("measure"):
        t = a.set_index("basket").sort_index()
        expected = base if kind == "level" else (base-base.at[CORE]).drop(CORE)
        assert t.index.equals(expected.index)
        same(t.daily_bp, expected, 1e-9)
        assert t.block_se_bp.ge(0).all()
        same(t.lower_bp, t.daily_bp-critical*t.block_se_bp)
        same(t.upper_bp, t.daily_bp+critical*t.block_se_bp)
        ok = t.block_se_bp.gt(0)
        assert t.statistic.isna().eq(~ok).all()
        same(t.loc[ok, "statistic"], t.loc[ok, "daily_bp"]/t.loc[ok, "block_se_bp"])
        a = peaks.maximum.to_numpy()
        cut = t.loc[ok, "statistic"]-1e-11/t.loc[ok, "block_se_bp"]
        counts = np.concatenate([(a[:, None] >= part).sum(axis=0)
                                 for part in np.array_split(cut.to_numpy(), 50)])
        same(t.loc[ok, "adjusted_p"], (counts+1)/20001, 1e-10)
        assert t.adjusted_p.between(t.raw_p, 1).all() and t.raw_p.gt(0).all()
        assert t.loc[~ok, "adjusted_p"].eq(1).all()
        same(t.raw_p*20001, np.round(t.raw_p*20001), 1e-7)
        if kind == "level":
            old = read(root/"test/joint_inference.csv")
            old = old[old.block.eq(20) & old.rule.eq("B.3") & old.family.eq("primary")].iloc[0]
            same(t.loc[CORE, ["raw_p", "block_se_bp", "statistic"]].to_numpy(dtype=float),
                 [old.unadjusted, old.block_se_bp, old.statistic])
    print("Recomputed all", len(tests), "adjustments from", len(peaks), "common maxima")


def check_bridge(root):
    book = read(root/"test/trio_bridge.csv")
    old = pd.concat([read(OLD/"daily.csv"), read(OLD/"cycle/daily.csv")])
    reported = pd.concat([read(OLD/"holdout.csv"), read(OLD/"cycle/summary.csv")]).set_index("rule")
    new = pd.concat([daily(root, w) for w in WINDOWS[1:]])
    links = {"A.F": "F.SPY", "A.V": "V.SPY", "B.S": "B.3", "M.B.QQQ": "M.QQQ", "C.X": "X.65"}
    required = {k.split("/")[0] for k in new.columns if k[0] in "BFMVX" and k.endswith("/base")}
    assert len(book) == 31 and set(book.rule) == required and book.rule.is_unique
    for row in book.itertuples():
        assert links[row.prior] == row.reference and row.rule[:2] == row.reference[:2]
        x = old[old.rule.eq(row.prior)].set_index("date").ret
        assert len(x) == row.old_days and x.index[-1] == row.old_end
        same(pct(x), row.old_entire_pct)
        same(pct(x), reported.at[row.prior, "total_pct"], 1e-6)
        overlap = new.loc[new.index.isin(x.index)]
        assert (row.start, row.end, row.days) == (overlap.index[0], overlap.index[-1], len(overlap))
        same(pct(x.loc[overlap.index]), row.old_overlap_pct)
        tail = x.loc[x.index > row.end]
        same(pct(tail) if len(tail) else np.nan, row.old_later_pct)
        a = overlap[row.rule+"/base"]
        b = overlap[row.reference+"/base"]
        same([pct(a), pct(b), pct(overlap[row.rule+"/stress"]), (a-b).mean()*1e4,
              pct(a.sort_values().iloc[:-5]), pct(b.sort_values().iloc[:-5])],
             [row.new_overlap_pct, row.new_reference_pct, row.new_overlap_stress_pct,
              row.new_minus_reference_bp, row.new_overlap_ex_five_pct, row.new_reference_ex_five_pct])
    print("All 31 historical-window comparisons and five earlier totals match")


def price_input():
    """Private, reduced input for an independent Node implementation. Never saved."""
    import exchange_calendars as xc
    cal = xc.get_calendar("XNYS", start="2014-12-01", end="2026-04-30")
    days = {}
    for month in pd.period_range("2015-01", "2026-03", freq="M"):
        dates = cal.sessions_in_range(month.start_time, month.end_time.normalize())
        path = HOME/".cache/minutes"/(str(month)+"-funds.parquet")
        f = pd.read_parquet(path, columns=["symbol", "day", "minute", "open", "close", "volume"])
        f = f[f.symbol.isin(FUNDS)].sort_values(["day", "symbol", "minute"])
        index = ["day", "symbol"]
        assert not f.duplicated(index+["minute"]).any()
        def subset(x):
            return f[f.minute.eq(x)].set_index(index)
        tab = pd.DataFrame({"last": f.groupby(index, observed=True).close.last()})
        tab["first"] = subset(0).close
        tab["signal"] = subset(59).close
        tab["size"] = f[f.minute.between(55, 59)].groupby(index, observed=True).volume.sum()
        for m in (61, 65, 386, 387, 388, 389):
            tab[str(m)] = subset(m).open
        tab = tab.fillna(0)
        for j, date in enumerate(dates):
            valid = date not in cal.early_closes and date not in cal.late_opens
            data = tab.loc[j].to_dict("split") if valid and j in tab.index.get_level_values(0) else None
            days[str(date.date())] = dict(zip(data["index"], data["data"], strict=True)) if data else {}
    assert len(days) == 2827
    return json.dumps(dict(days=days, funds=FUNDS), allow_nan=False).encode("ascii")


def check_resampling(root, labels, wire):
    """Recreate all maxima from independently replayed Node daily returns.

    The generator uses multiplicities of single days and variances of
    rolled sums. Use multiplicities of block starts, a separate truncated
    block, and lagged covariances instead. Keep only a batch in memory.
    """
    returns = np.frombuffer(wire, dtype="<f8").reshape(len(labels), 813)
    n = returns.shape[1]
    reps, span = 20000, 20
    full, last = divmod(n, span)
    assert (full, last) == (40, 13) and len(labels) == 16279
    starts = np.random.default_rng([20261230, n, span]).integers(n, size=(reps, full+1))
    count = np.zeros((reps, n))
    np.add.at(count, (np.arange(reps)[:, None], starts[:, :-1]), 1)
    assert np.all(count.sum(1) == full)
    ref = read(root/"test/trio_tests.csv.gz")
    tables = {k: g.set_index("basket") for k, g in ref.groupby("measure")}
    observed = read(root/"test/trio_max.csv.gz")
    upper = np.full(reps, -np.inf)
    lower = np.full(reps, np.inf)

    def samples(x):
        complete = sum(np.roll(x, -k, axis=0) for k in range(span))
        tail = sum(np.roll(x, -k, axis=0) for k in range(last))
        return (count @ complete+tail[starts[:, -1]])/n

    core = labels.index(CORE)
    delta = returns-returns.mean(axis=1, keepdims=True)
    core_draws = samples(delta[core, :, None])
    for start in range(0, len(labels), 256):
        stop = min(start+256, len(labels))
        keep = np.arange(start, stop)
        change = delta[start:stop].T
        draws = samples(change)
        for kind in ("level", "vs_core"):
            ids = keep if kind == "level" else keep[keep != core]
            use = [labels[i] for i in ids]
            listed = tables[kind].loc[use]
            x = change if kind == "level" else change[:, keep != core]-delta[core, :, None]
            sample = draws if kind == "level" else draws[:, keep != core]-core_draws
            actual = returns[ids].mean(1)
            if kind == "vs_core":
                actual -= returns[core].mean()
            variance = (x*x).sum(0)
            for lag in range(1, span):
                pairs = full*(span-lag)+max(0, last-lag)
                variance += 2*pairs*(x*np.roll(x, lag, axis=0)).mean(0)
            se = np.sqrt(np.maximum(0., variance))/n
            assert (se > 0).all()  # All published comparisons vary.
            raw = (1+(sample >= actual-1e-15).sum(axis=0))/(reps+1)
            same(listed.daily_bp, actual*1e4)
            same(listed.block_se_bp, se*1e4)
            same(listed.raw_p, raw, 1e-10)
            upper = np.maximum(upper, np.max(sample/se, axis=1))
            lower = np.minimum(lower, np.min(sample/se, axis=1))
    same(observed.maximum, upper, 1e-9)
    same(observed.absolute, np.maximum(upper, -lower), 1e-9)
    print("Independently rebuilt all 32,557 statistics and 20,000 pairs of maxima")


def verify(root, tape=False):
    if not __debug__:
        raise RuntimeError("Run without -O")
    paths = read(root/"test/trio_paths.csv.gz")
    check_paths(root, paths)
    check_search(root, paths)
    check_bridge(root)
    if tape:
        result = subprocess.run(["node", str(HOME/"audit_trios.mjs"), str(root.resolve()), "--daily"],
                                input=price_input(), stdout=subprocess.PIPE, check=True)
        labels = paths.loc[paths.window.eq("test"), "basket"].tolist()
        check_resampling(root, labels, result.stdout)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    cli.add_argument("--tape", action="store_true", help="Extra independent replay from cached fund bars via Node")
    args = cli.parse_args()
    verify(args.out, args.tape)
