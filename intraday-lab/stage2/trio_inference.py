"""Single-step selection cost for all prelisted triples and paired differences.

This is exploratory, even if an individual column clears the maximum. All
funds were already in the research and share market and data exposures.
"""
import numpy as np
import pandas as pd

from inputs import PARENT
from scoring import publish
from stats import B, SEED, compounds


def weights(n, span, reps):
    """Same start sequence as stats.circular; save counts, not a resampling cube."""
    if not 1 <= span <= n:
        raise ValueError(span)
    rng = np.random.default_rng([SEED, n, span])
    counts = np.empty((reps, n))
    for k in range(0, reps, 256):
        m = min(256, reps-k)
        starts = rng.integers(n, size=(m, (n-1)//span+1))
        dates = (starts[:, :, None]+np.arange(span)) % n
        sampled = dates.reshape(m, -1)[:, :n]+np.arange(m)[:, None]*n
        counts[k:k+m] = np.bincount(sampled.ravel(), minlength=m*n).reshape(m, n)
    assert np.all(counts.sum(1) == n)
    return (counts-1.)/n


def standard_error(x, span):
    n = len(x)
    full, last = divmod(n-1, span)
    c = np.vstack([np.zeros((1, x.shape[1])), np.cumsum(np.vstack([x, x[:span]]), 0)])
    def variance(width):
        return (c[width:width+n]-c[:n]).var(0)
    se = np.sqrt(full*variance(span)+variance(last+1))/n
    se[np.ptp(x, axis=0) < 1e-14] = 0.
    return se


def maximum(paths, labels, core, span=20, reps=B, width=384):
    """At most one small group of columns in memory, always the same draws."""
    if not np.isfinite(paths).all() or paths.shape[1] != len(labels):
        raise ValueError("Invalid daily matrix")
    w = weights(len(paths), span, reps)
    maxima = np.full(reps, -np.inf)
    abs_max = np.zeros(reps)
    output = []
    for contrast in (False, True):
        for k in range(0, len(labels), width):
            ids = [i for i in range(k, min(k+width, len(labels))) if not contrast or i != core]
            if not ids:
                continue
            x = paths[:, ids]
            if contrast:
                x = x-paths[:, [core]]
            avg = x.mean(axis=0)
            se = standard_error(x, span)
            ok = se > 0
            raw = np.ones(len(ids))
            statistic = np.full(len(ids), np.nan)
            if ok.any():
                draws = w @ x[:, ok]
                raw[ok] = (1+(draws >= avg[ok]-1e-15).sum(axis=0))/(reps+1)
                draws /= se[ok]
                statistic[ok] = avg[ok]/se[ok]
                maxima = np.maximum(maxima, draws.max(axis=1))
                abs_max = np.maximum(abs_max, np.maximum(maxima, -draws.min(axis=1)))
            output.append(pd.DataFrame(dict(measure="vs_core" if contrast else "level",
                basket=[labels[i] for i in ids], daily_bp=avg*1e4, block_se_bp=se*1e4,
                statistic=statistic, raw_p=raw)))
    if not np.isfinite(maxima).all():
        raise ValueError("No varying accounts")
    result = pd.concat(output, ignore_index=True)
    threshold = np.quantile(abs_max, .95)
    result["adjusted_p"] = 1.
    ok = result.block_se_bp.gt(0)
    cut = result.loc[ok, "statistic"]-1e-11/result.loc[ok, "block_se_bp"]
    tails = reps-np.searchsorted(np.sort(maxima), cut, side="left")
    result.loc[ok, "adjusted_p"] = (1+tails)/(1+reps)
    result["lower_bp"] = result.daily_bp-result.block_se_bp*threshold
    result["upper_bp"] = result.daily_bp+result.block_se_bp*threshold
    assert (result.adjusted_p >= result.raw_p).all()
    return result, pd.DataFrame(dict(draw=np.arange(1, reps+1), maximum=maxima, absolute=abs_max))


def first_stage_bridge(root):
    """Historical overlap of *reported* windows, without resizing either account."""
    def read(path):
        return pd.read_csv(path, float_precision="round_trip", parse_dates=["date"], index_col="date")
    older = PARENT/"results"
    old = pd.concat([read(older/"daily.csv"), read(older/"cycle/daily.csv")])
    daily = pd.concat([read(root/(w+"/"+w+"/daily.csv.gz")) for w in ("validate", "test")])
    primary = {"B.S": "B.3", "M.B.QQQ": "M.QQQ", "A.V": "V.SPY", "A.F": "F.SPY", "C.X": "X.65"}
    records = []
    for prior, main in primary.items():
        prev = old[old.rule.eq(prior)].ret.sort_index()
        assert prev.index.is_unique and daily.index.is_unique
        common = prev.index.intersection(daily.index)
        assert prev.index[:len(common)].equals(common)
        after = prev.loc[prev.index > common[-1]]
        choices = [c.split("/")[0] for c in daily if c.startswith(main[:2]) and c.endswith("/base")]
        def pct(x):
            return 100*compounds(np.asarray(x)) if len(x) else np.nan
        for name in sorted(choices):
            x = daily.loc[common, name+"/base"]
            stress = daily.loc[common, name+"/stress"]
            y = daily.loc[common, main+"/base"]
            same = pd.DataFrame({"old": prev.loc[common], "new": x})
            assert not same.isna().any().any()
            records.append(dict(prior=prior, reference=main, rule=name, start=common[0], end=common[-1],
                days=len(common), old_end=prev.index[-1], old_days=len(prev), old_entire_pct=pct(prev),
                old_overlap_pct=pct(prev.loc[common]), old_later_pct=pct(after),
                new_overlap_pct=pct(x), new_overlap_stress_pct=pct(stress), new_reference_pct=pct(y),
                new_minus_reference_bp=(x-y).mean()*1e4,
                new_overlap_ex_five_pct=pct(x.drop(x.nlargest(5).index)),
                new_reference_ex_five_pct=pct(y.drop(y.nlargest(5).index))))
    assert len(records) == 31
    return pd.DataFrame(records)


def calibrate(paths, rosters, root):
    key = rosters.labels[rosters.core]
    tests, null = maximum(paths, rosters.labels, rosters.core)
    reference = pd.read_csv(root/"test/test/inference.csv")
    raw = reference.loc[reference.rule.eq("B.3"), "p"].item()
    np.testing.assert_allclose(tests.loc[tests.basket.eq(key), "raw_p"].item(), raw, atol=1e-12, rtol=0.)
    assert len(tests) == 32557
    print("Synchronized", B, "draws for", len(tests), "level and relative comparisons", flush=True)
    publish(tests, root/"test/trio_tests.csv.gz", precision="%.12g")
    publish(null, root/"test/trio_max.csv.gz", precision="%.12g")
    publish(first_stage_bridge(root), root/"test/trio_bridge.csv", precision="%.12g")
