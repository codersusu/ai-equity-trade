"""Independent test of the synchronized maximum statistic and its simultaneous intervals."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from verify_extra import HOME, agree, read


def centered_method(x, length):
    """Use circular autocovariances for the SE and explicit day multiplicities for draws."""
    n = len(x)
    mean = x.mean(axis=0)
    y = x-mean
    full, last = divmod(n-1, length)
    last += 1
    var = n*(y*y).mean(0)
    for lag in range(1, length):
        pairs = full*(length-lag)+max(0, last-lag)
        var += 2*pairs*(y*np.roll(y, lag, axis=0)).mean(0)
    se = np.sqrt(np.maximum(0., var))/n
    valid = np.ptp(x, axis=0) >= 1e-14
    se[~valid] = 0.
    assert (se[valid] > 0).all()
    rng = np.random.default_rng([20261230, n, length])
    samples = np.empty((20_000, x.shape[1]))
    for i in range(0, len(samples), 200):
        offsets = rng.integers(n, size=(200, full+1))
        dates = (offsets[:, :, None]+np.arange(length)) % n
        chosen = dates.reshape(200, -1)[:, :n]+np.arange(200)[:, None]*n
        occurrences = np.bincount(chosen.ravel(), minlength=200*n).reshape(200, n)
        assert np.all(occurrences.sum(axis=1) == n)
        samples[i:i+200] = occurrences @ y/n
    return mean, valid, se, samples


def verify(root):
    if not __debug__:
        raise RuntimeError("Run without -O")
    f = root/"test/test"
    daily = read(f/"daily.csv.gz")
    t = read(root/"test/joint_inference.csv")
    assert len(daily) == 813 and len(t) == 213
    assert t.days.eq(813).all() and t.reps.eq(20_000).all()
    assert not t.duplicated(["family", "block", "rule"]).any()
    for family, n, name in [("primary", 42, "inference"), ("paired", 29, "paired")]:
        old = read(f/(name+".csv"))
        ref = old[old.family.eq(family)].set_index("rule").sort_index()
        assert len(ref) == n
        paths = []
        for label in ref.index:
            terms = [daily[k+"/base"].to_numpy() for k in label.split(" vs ")]
            paths.append(terms[0] if family == "primary" else terms[0]-terms[1])
        for length, p in ((5, "p5"), (20, "p"), (60, "p60")):
            z = t[t.family.eq(family) & t.block.eq(length)].set_index("rule").sort_index()
            assert z.index.equals(ref.index)
            mean, ok, se, raw = centered_method(np.column_stack(paths), length)
            agree(z.daily_bp, mean*1e4)
            agree(z.block_se_bp, se*1e4)
            agree(z.holm, ref[p+"_holm"], 1e-10)
            agree(z.unadjusted, ref[p], 1e-10)
            assert z.statistic.isna().equals(pd.Series(~ok, index=z.index))
            stat = mean[ok]/se[ok]
            null = raw[:, ok]/se[ok]
            agree(stat, z.statistic[ok])
            peak = np.max(null, axis=1)
            critical = np.quantile(np.max(np.abs(null), axis=1), .95)
            agree(z.critical_95, critical)
            agree(z.lower_bp, 1e4*(mean-se*critical))
            agree(z.upper_bp, 1e4*(mean+se*critical))
            agree(z.loc[~ok, ["step_down", "maximum"]], 1.)
            exact, steps = [], []
            for v, e in zip(stat, se[ok], strict=True):
                # Search the full set from scratch, removing only the larger values.
                best = np.max(null[:, stat <= v], axis=1)
                exact.append((1+(peak >= v-1e-15/e).sum())/20_001)
                steps.append((1+(best >= v-1e-15/e).sum())/20_001)
            adjusted = [max(val for val, u in zip(steps, stat, strict=True) if u >= v) for v in stat]
            agree(z.maximum[ok], exact, 1e-10)
            agree(z.step_down[ok], adjusted, 1e-10)
    print("Verified 213 original tails, synchronized maxima, step-down probabilities and confidence intervals")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
