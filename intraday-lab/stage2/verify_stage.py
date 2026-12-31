"""Verify published stage-two accounts independently, without a market feed.

Only numpy and pandas are required. No strategy, cost, stats, or exchange
calendar module is imported. The independent resampler counts repetitions
of each observed day rather than taking returns from block prefix sums.
"""
import argparse
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

HOME = Path(__file__).resolve().parent
OUT = HOME/"results"
BASES = ("base", "free", "zero_commission", "stress", "late", "stress_late",
         "10k", "historical", "half", "partial", "outage5", "stock15")
FEES = ["commission", "regulatory", "spread", "slip", "outage_cost"]


def csv(root, name):
    return pd.read_csv(root/name, float_precision="round_trip", low_memory=False, keep_default_na=False, na_values=[""])


def digest(root):
    data = []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            with path.open("rb") as f:
                checksum = hashlib.file_digest(f, "sha256").hexdigest()
            data.append(f"{checksum}  {path.relative_to(root).as_posix()}\n")
    return "".join(data)


def near(x, y, tol=2e-8, scale=1e-8):
    np.testing.assert_allclose(x, y, rtol=scale, atol=tol, equal_nan=True)


def returns(folder, filename="daily.csv.gz"):
    data = csv(folder, filename)
    data.index = pd.DatetimeIndex(data.pop("date"))
    assert data.index.is_monotonic_increasing and data.index.is_unique
    assert (data.index.dayofweek <= 4).all() and (data.to_numpy() > -1).all()
    assert np.isfinite(data.values).all()
    return data


def metrics(data, summary):
    assert set(data.columns) == set(summary.index) and summary.index.is_unique
    y = summary.loc[data.columns]
    x = data.to_numpy()
    days = len(x)
    w = np.vstack([np.ones(x.shape[1]), np.cumprod(1+x, axis=0)])
    assert y.days.eq(days).all()
    near((w[-1]-1)*100, y.total_pct)
    near((w[-1]**(252/days)-1)*100, y.cagr_pct)
    near(x.mean(0)*10000, y.mean_day_bp)
    sigma = x.std(0, ddof=1)
    near(np.sqrt(252)*x.mean(0)/np.where(sigma > 0, sigma, np.nan), y.sharpe)
    near((w/np.maximum.accumulate(w, axis=0)-1).min(0)*100, y.max_dd_pct)
    near(x.min(0)*100, y.worst_day_pct)
    near(x.max(0)*100, y.best_day_pct)
    ordered = np.sort(x, axis=0)
    near(((ordered[:-1]+1).prod(0)-1)*100, y.ex_top_pct)
    near(((ordered[:-5]+1).prod(0)-1)*100, y.ex_five_pct)
    by_year = (1+data).groupby(data.index.year).prod()
    complete = data.groupby(data.index.year).size() >= 240
    near(((by_year.loc[complete] > 1).sum()).values, y.positive_complete_years)
    near((by_year.max()-1)*100, y.best_year_pct)
    near((by_year.prod()/by_year.max()-1)*100, y.ex_year_pct)
    near(y.gross_usd-y.costs_usd, y.net_usd, tol=5e-5)
    near(y[[k+"_usd" for k in FEES]].sum(axis=1), y.costs_usd, tol=5e-5)
    assert (y.signals == y.trades+y.missed).all()
    if "scenario" in y:
        principal = np.where(y.scenario.eq("10k"), 10_000., 30_000.)
    else:
        principal = 30_000.
    near(principal*(w[-1]-1), y.net_usd, tol=1e-5)


def verify_trades(folder, primary, summary):
    t = csv(folder, "trades.csv.gz")
    miss = csv(folder, "missed.csv.gz")
    assert set(t.rule) <= set(primary.columns)
    merged = pd.concat([x[["rule", "date", "symbol"]] for x in (t, miss)])
    assert not merged.duplicated().any()
    assert t.qty.eq(t.requested).all() and t.qty.gt(0).all()
    assert t.entry_plan.eq(t.decide+1).all() and t.entry_min.eq(t.entry_plan).all()
    assert t.entry_min.lt(t.exit_plan).all() and t.exit_min.ge(t.exit_plan).all()
    assert t.exit_min.le(390).all() and t.exit_min.eq(390).eq(t.outage.eq(1)).all()
    assert t[FEES].ge(0).all().all()
    near(t.gross-t[FEES].sum(axis=1), t.pnl, tol=1e-6)
    # Minimum fee, share cap and levies. Infer turnover from the reported
    # half-spread charge, not the proprietary minute-level reference.
    half = t.group.map({"core": .5, "sector": 1., "style": 1.,
                         "industry": 1.5, "overseas": 1.5}).fillna(2.)
    near(t.slip, t.spread)
    total = t.spread*1e4/half
    buy = (total-t.gross)/2
    sell = (total+t.gross)/2
    assert buy.gt(0).all() and sell.gt(0).all()
    near(t.gross/buy*1e4, t.gross_bp)
    near(t.pnl/buy*1e4, t.net_bp)
    net_sale = sell*(1-half/5000)-t.outage_cost
    net_buy = buy*(1+half/5000)
    near(sell*.005*t.outage, t.outage_cost)
    def up(a):
        return np.ceil(a*100-1e-9)/100
    def commission(leg):
        return up(np.minimum(.01*leg, np.maximum(1., .005*t.qty)))
    near(commission(net_buy)+commission(net_sale), t.commission)
    levies = 2*up(.000003*t.qty)+up(20.60*net_sale/1e6)+up(np.minimum(9.79, .000195*t.qty))
    near(levies, t.regulatory)
    t["notional"] = buy
    t.date = pd.to_datetime(t.date)
    principal = (1+primary).cumprod().shift(1, fill_value=1.)*30_000
    nav = principal.to_numpy()[primary.index.get_indexer(t.date), primary.columns.get_indexer(t.rule)]
    near(t.contribution, t.pnl/nav, tol=1e-11)
    assert t.date.isin(primary.index).all()
    day = t.groupby(["date", "rule"])[["pnl", "notional"]].sum()
    pnl = day.pnl.unstack().reindex_like(primary).fillna(0.)
    used = day.notional.unstack().reindex_like(primary).fillna(0.)
    near(primary.to_numpy(), (pnl/principal).values, tol=1e-11)
    x = summary.loc[primary.columns]
    near((used/principal).mean()*100, x.mean_exposure_pct)
    near(miss.groupby("rule").size().reindex(x.index, fill_value=0), x.missed)
    a = t.groupby("rule")
    near(a.size().reindex(x.index, fill_value=0), x.trades)
    near(a.date.nunique().reindex(x.index, fill_value=0), x.active)
    near(a.outage.sum().reindex(x.index, fill_value=0), x.unresolved)
    near(a.gross_bp.mean().reindex(x.index), x.gross_bp)
    near(a.net_bp.mean().reindex(x.index), x.net_bp)
    near(a.net_bp.median().reindex(x.index), x.median_net_bp)
    near(t.pnl.gt(0).groupby(t.rule).mean().reindex(x.index)*100, x.win_pct)
    for k in ["gross", *FEES]:
        near(a[k].sum().reindex(x.index, fill_value=0), x[k+"_usd"], tol=1e-5)
    # Each holding or industry removal leaves its original capital idle.
    split = csv(folder, "concentration.csv.gz")
    for dim in ("group", "symbol"):
        z = split[split.dimension == dim].set_index(["rule", "name"])
        by = t.groupby(["rule", dim]).agg(trades=("qty", "size"), net_usd=("pnl", "sum"),
                                        contribution_bp=("contribution", "sum"))
        by.index.names = z.index.names
        assert set(z.index) == set(by.index) and z.index.is_unique
        z = z.loc[by.index]
        near(by.trades, z.trades)
        near(by.net_usd, z.net_usd, tol=1e-6)
        near(by.contribution_bp*1e4, z.contribution_bp, tol=1e-6)
        parts = t.groupby(["rule", dim, "date"]).contribution.sum().reset_index()
        current = primary.to_numpy()[primary.index.get_indexer(parts.date), primary.columns.get_indexer(parts.rule)]
        parts["ratio"] = (1+current-parts.contribution)/(1+current)
        prod = parts.groupby(["rule", dim]).ratio.prod()
        recalculated = prod.to_numpy()*(primary+1).prod().reindex(prod.index.get_level_values(0)).values
        near((recalculated-1)*100, z.ex_group_pct, tol=1e-6)
    return len(t), len(miss)


def adjust(values):
    order = np.argsort(values)
    sorted_p = np.asarray(values)[order]
    raw = sorted_p*np.arange(len(order), 0, -1)
    return np.maximum.accumulate(np.clip(raw, 0., 1.))[np.argsort(order)]


def resample(values, span):
    n, cols = values.shape
    rng = np.random.default_rng([20261230, n, span])
    reps = 20_000
    draws = np.empty((reps, cols))
    blocks = (n-1)//span+1
    lengths = np.full(blocks, span)
    lengths[-1] = n-(blocks-1)*span
    # Count how often each day appears in the resampled path. Accumulate
    # +1/-1 at interval boundaries on a doubled calendar and fold in half.
    for i in range(0, reps, 1024):
        count = min(reps-i, 1024)
        offsets = rng.integers(0, n, (count, blocks))
        steps = np.zeros((count, n*2), dtype=np.int16)
        rows = np.arange(count)[:, None]
        np.add.at(steps, (rows, offsets), 1)
        np.add.at(steps, (rows, offsets+lengths), -1)
        times = steps.cumsum(axis=1, dtype=np.int16)
        weights = times[:, :n]+times[:, n:]
        assert (weights.sum(1) == n).all()
        draws[i:i+count] = (weights.astype(float) @ values)/n
    positive = draws >= (2*values.mean(0)-1e-15)
    p = (positive.sum(0)+1)/(reps+1)
    p[np.ptp(values, axis=0) < 1e-14] = 1.
    return p, np.quantile(draws, [.025, .975], axis=0)*1e4


def check_inference(folder, primary, other, full):
    test = csv(folder, "inference.csv")
    paired = csv(folder, "paired.csv")
    assert len(test) == 198 and len(paired) == 29
    assert test.groupby("family").size().to_dict() == {"primary": 42, "diagnostic": 156}
    diagnostic = test[test.family == "diagnostic"].rule
    decisions = test[test.family == "primary"].rule
    assert set(decisions) == set(primary.columns) and set(diagnostic) == set(other.columns)
    assert test.rule.iloc[:42].equals(decisions)
    columns = [primary[k] for k in decisions]+[other[k] for k in diagnostic]
    anchors = {"B": "B.3", "M": "M.QQQ", "F": "F.SPY", "V": "V.SPY", "X": "X.65"}
    required = {f"{k} vs {anchors[k[0]]}" for k in primary
                if k[0] in anchors and k != anchors[k[0]]}
    assert set(paired.rule) == required | {k+" vs X.sp" for k in ("X.100", "X.sec", "X.ex")}
    for label in paired.rule:
        name, base = label.split(" vs ")
        columns.append(primary[name]-primary[base])
    values = np.column_stack(columns)
    assert np.isfinite(values).all()
    all_rows = pd.concat([test, paired], ignore_index=True)
    near(values.mean(0)*10000, all_rows.daily_bp)
    for k, span in (("p", 20), ("p5", 5), ("p60", 60)):
        p = all_rows[k].to_numpy()
        if full:
            actual, (lo, hi) = resample(values, span)
            near(actual, p, tol=1e-12)
            if span == 20:
                near(lo, all_rows.low_bp, tol=1e-10)
                near(hi, all_rows.high_bp, tol=1e-10)
        group = np.r_[adjust(p[:42]), adjust(p[42:198]), adjust(p[198:])]
        near(group, all_rows[k+"_holm"], tol=1e-10)
    near(adjust(test.p), test.holm_all_198)
    return test[test.family == "primary"].set_index("rule")


def check_gate(folder, verify, test, inference):
    actual = csv(folder, "admission.csv").set_index("rule").sort_index()
    a = test[test.scenario.eq("base")].set_index("rule").sort_index()
    assert a.index.equals(actual.index)
    rules = pd.DataFrame(index=a.index)
    rules["validation"] = verify.total_pct.gt(0)
    rules["active"] = a.active.ge(30)
    rules["annual"] = a.cagr_pct.ge(3)
    rules["sharpe"] = a.sharpe.ge(1)
    rules["holm"] = inference.p_holm.lt(.05)
    rules["years"] = a.positive_complete_years.ge(2)
    for case in ("stress", "late", "stress_late"):
        rules[case] = test[test.scenario.eq(case)].set_index("rule").total_pct.gt(0)
    rules["ex_five"] = a.ex_five_pct.gt(0)
    rules["ex_year"] = a.ex_year_pct.gt(0)
    rules["exits"] = test.groupby("rule").unresolved.sum().eq(0)
    assert rules.notna().all().all()
    rules["passed"] = rules.all(axis=1)
    pd.testing.assert_frame_equal(actual, rules.astype(int), check_names=False)
    print("Gates independently checked. Admitted:", list(rules.index[rules.passed]))


def verify_stage(scope, w, primary, other):
    summary = csv(scope, "summary.csv")
    summary = summary[summary.window.eq(w)].copy()
    assert len(summary) == 42*12 and summary.groupby("rule").size().eq(12).all()
    assert set(summary.scenario) == set(BASES)
    summary.index = summary.rule+"/"+summary.scenario
    metrics(primary, summary)
    base = summary[summary.scenario.eq("base")].set_index("rule")
    net = primary.filter(regex="/base$").copy()
    net.columns = net.columns.str.split("/").str[0]
    assert len(net.columns) == 42 and other.shape == (len(net), 156)
    assert other.index.equals(net.index)
    signals = csv(scope/w, "single.csv").set_index("rule")
    metrics(other, signals)
    count, misses = verify_trades(scope/w, net, base)
    print(w, "sessions", len(net), "round trips", count, "misses", misses)
    return summary, base, net


def nominations(root, other):
    trained = csv(root, "training.csv").set_index("rule")
    metrics(other, trained)
    rows = csv(root, "selection.csv")
    assert set(rows.account) == {"B.fit", "M.fit", "V.fit", "F.fit"} and len(rows) == 4
    for row in rows.itertuples():
        eligible = trained[(trained.active >= 20) & (trained.family == row.account[0])]
        best = eligible.sort_values(["sharpe", "symbol"], ascending=[False, True]).iloc[0]
        assert row.rule == best.name and row.symbol == best.symbol
        near([row.active, row.sharpe, row.cagr_pct, row.total_pct],
             [best.active, best.sharpe, best.cagr_pct, best.total_pct])


def verify(root=OUT, full=True, validation_only=False, release=True):
    if not __debug__:
        raise RuntimeError("Run without -O so integrity assertions remain active")
    if release:
        assert (HOME/"results.sha256").read_text() == digest(root), "Published files changed"
    assert (root/"validation.sha256").read_text() == digest(root/"validate")
    periods = ["develop", "validate"] if validation_only else ["develop", "validate", "test"]
    previous, full_index = None, []
    for w in periods:
        scope = root/("test" if w == "test" else "validate")
        path = scope/w
        data = returns(path)
        single = returns(path, "single_daily.csv.gz")
        full_index.extend(data.index)
        summary, base, net = verify_stage(scope, w, data, single)
        for k in csv(root, "selection.csv").itertuples():
            near(net[k.account], single[k.rule], tol=1e-13)
        for rule in ("M.QQQ", "F.SPY", "V.SPY"):
            near(net[rule], single[rule], tol=1e-13)
        if w == "develop":
            nominations(root, single)
        elif w == "validate":
            previous = base
        else:
            infer = check_inference(path, net, single, full)
            check_gate(path, previous, summary, infer)
            all_days = returns(scope, "continuous_daily.csv.gz")
            assert all_days.index.equals(pd.DatetimeIndex(full_index))
            long_run = csv(scope, "continuous.csv")
            long_run.index = long_run.rule+"/"+long_run.scenario
            assert len(long_run) == 42*5
            metrics(all_days, long_run)
    print("OK", "resampling checked" if full and not validation_only else "resampling skipped")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    cli.add_argument("--fast", action="store_true", help="skip the independent bootstrap draws")
    cli.add_argument("--validation-only", action="store_true")
    cli.add_argument("--regenerated", action="store_true",
                     help="check internal consistency before pinning output SHA-256")
    args = cli.parse_args()
    verify(args.out, not args.fast, args.validation_only, not args.regenerated)
