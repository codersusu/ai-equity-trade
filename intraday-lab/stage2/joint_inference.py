"""Dependence-aware sensitivity for the locked 42 levels and 29 contrasts.

Read the published arithmetic daily paths only. Common draws, fixed circular
block standard errors, and a one-sided step-down maximum statistic. This
diagnostic never promotes an account or changes any original gate.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from scoring import OUT, publish
from stats import B, SEED

INTERVALS = [(20, "p"), (5, "p5"), (60, "p60")]


def draws(values, span, reps=B):
    """Circular block means and exact conditional standard error of each mean."""
    n, size = values.shape
    if not 1 <= span <= n or not np.isfinite(values).all():
        raise ValueError("Invalid sample")
    full, last = divmod(n-1, span)
    last += 1
    cumulative = np.concatenate((np.zeros((1, size)), np.tile(values, (2, 1)).cumsum(axis=0)))
    a = cumulative[span:span+n]-cumulative[:n]
    b = cumulative[last:last+n]-cumulative[:n]
    se = np.sqrt(full*a.var(0)+b.var(0))/n
    se[np.ptp(values, axis=0) < 1e-14] = 0.
    rng = np.random.default_rng([SEED, n, span])
    result = np.empty((reps, size))
    for start in range(0, reps, 128):
        m = min(128, reps-start)
        ids = rng.integers(n, size=(m, full+1))
        result[start:start+m] = (a[ids[:, :-1]].sum(1)+b[ids[:, -1]])/n
    return result, se


def family_test(observed, resampled, se):
    """Recenter each column; take the same maximum within each synchronized draw."""
    valid = se > 0
    if not valid.any():
        raise ValueError("No non-constant comparison")
    score = np.divide(observed, se, out=np.full_like(se, np.nan), where=valid)
    ranked = np.flatnonzero(valid)
    ranked = ranked[np.argsort(-score[ranked], kind="stable")]
    zeroed = resampled[:, ranked]-observed[ranked]
    sample = zeroed/se[ranked]
    # The directional test and original small floating-point tolerance.
    cutoff = (observed[ranked]-1e-15)/se[ranked]
    suffix = np.maximum.accumulate(sample[:, ::-1], axis=1)[:, ::-1]
    result = np.ones((len(se), 3))
    for j, matrix in enumerate((sample, suffix[:, :1], suffix)):
        result[ranked, j] = (1+(matrix >= cutoff).sum(0))/(len(resampled)+1)
    # Equal observed statistics are removed together; use the larger tail.
    order = score[ranked]
    ties = np.flatnonzero(np.r_[True, np.diff(order) != 0])
    p = result[ranked, 2]
    tied_p = np.repeat(np.maximum.reduceat(p, ties), np.diff(np.r_[ties, len(ranked)]))
    result[ranked, 2] = np.maximum.accumulate(tied_p)
    critical = np.quantile(np.abs(sample).max(axis=1), .95)
    assert (result[:, 0] <= result[:, 2]+1e-12).all()
    assert (result[:, 2] <= result[:, 1]+1e-12).all()
    return dict(block_se_bp=se*1e4, statistic=score, unadjusted=result[:, 0], maximum=result[:, 1],
                step_down=result[:, 2], critical_95=critical, lower_bp=(observed-critical*se)*1e4,
                upper_bp=(observed+critical*se)*1e4)


def families(root):
    folder = root/"test/test"
    daily = pd.read_csv(folder/"daily.csv.gz", index_col="date", float_precision="round_trip")
    assert len(daily) == 813 and daily.index.is_unique
    primary = pd.read_csv(folder/"inference.csv", float_precision="round_trip")
    primary = primary[primary.family.eq("primary")]
    pairs = pd.read_csv(folder/"paired.csv", float_precision="round_trip")
    assert len(primary) == 42 and len(pairs) == 29
    for name, old in [("primary", primary), ("paired", pairs)]:
        x = {}
        for label in old.rule:
            ticket = label.split(" vs ")
            series = daily[ticket[0]+"/base"]
            if name == "paired":
                series = series-daily[ticket[1]+"/base"]
            x[label] = series
        values = pd.DataFrame(x).to_numpy()
        np.testing.assert_allclose(values.mean(0)*1e4, old.daily_bp, rtol=0., atol=1e-10)
        yield name, old, values


def run(root=OUT):
    result = []
    for group, ref, values in families(root):
        for span, column in INTERVALS:
            estimates, se = draws(values, span)
            stats = family_test(values.mean(0), estimates, se)
            np.testing.assert_allclose(stats["unadjusted"], ref[column], atol=1e-12, rtol=0.)
            output = pd.DataFrame(dict(family=group, block=span, rule=ref.rule, days=len(values), reps=B,
                                       daily_bp=values.mean(0)*1e4, holm=ref[column+"_holm"], **stats))
            result.append(output)
            print("Reconciled", group, span, len(ref), "original tests", flush=True)
    table = pd.concat(result, ignore_index=True)
    publish(table, root/"test/joint_inference.csv", precision="%.14g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
