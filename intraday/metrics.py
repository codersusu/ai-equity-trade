"""Statistics are on calendar-indexed daily equity returns, including inactive days."""
import numpy as np
import pandas as pd

SEED = 20261230


def inference(returns, block=20, draws=20000):
    """Circular bootstrap via prefix sums. The last sampled block is truncated to n."""
    a = np.asarray(returns, dtype=float)
    n = len(a)
    if n < block or not np.isfinite(a).all():
        raise ValueError("Invalid bootstrap series")
    rng = np.random.default_rng(SEED)
    lengths = np.full((n + block - 1)//block, block)
    lengths[-1] = n - block*(len(lengths)-1)
    starts = rng.integers(n, size=(draws, len(lengths)))
    prefix = np.r_[0., np.cumsum(np.r_[a, a[:block]])]
    boots = (prefix[starts + lengths] - prefix[starts]).sum(axis=1)/n
    lo, hi = np.quantile(boots, [.025, .975])
    # Resampling after centering at H0: E[r] = 0. Single upper-tail alternative.
    p = (1 + np.count_nonzero(boots - a.mean() >= a.mean())) / (draws + 1)
    return 1e4 * lo, 1e4 * hi, p


def holm(p):
    p = np.asarray(p)
    if not ((p >= 0) & (p <= 1)).all():
        raise ValueError("Probabilities must be in [0,1]")
    order = np.argsort(p)
    out = np.empty(len(p))
    out[order] = np.minimum(1, np.maximum.accumulate(p[order]*np.arange(len(p), 0, -1)))
    return out


def compound(x):
    return np.expm1(np.log1p(x).sum())


def stats(x):
    a = np.asarray(x, dtype=float)
    if not np.isfinite(a).all() or np.any(a <= -1):
        raise ValueError("Invalid equity path")
    path = np.r_[1., np.cumprod(1+a)]
    sd = a.std(ddof=1)
    return dict(total_pct=100*(path[-1]-1), cagr_pct=100*(path[-1]**(252/len(a))-1),
                sharpe=a.mean()/sd*np.sqrt(252) if sd > 0 else np.nan,
                mdd_pct=100*(path / np.maximum.accumulate(path) - 1).min(),
                worst_day_pct=100*a.min())


def summary(f):
    trades = f.loc[f.trade]
    gross = trades.gross_bp if "gross_bp" in trades else trades.gross*1e4
    net = trades.net_bp if "net_bp" in trades else trades.net*1e4
    return dict(days=len(f), signals=int(f.signal.sum()), trades=len(trades),
                gross_bp=gross.mean(), net_bp=net.mean(), win_pct=(net > 0).mean()*100,
                day_bp=1e4*f.net.mean(), **stats(f.net))


def contrast(f):
    # A drift control matched on average trading frequency, estimated ex post.
    use = f.bench_traded.sum()
    weight = f.trade.sum() / max(1, use)
    diff = f.net - f.benchmark*weight
    lo, hi, p = inference(f.net)
    dlo, dhi, _ = inference(diff)
    year = f.net.groupby(f.index.year).apply(compound)
    top = year.idxmax()
    return dict(ci_low_day_bp=lo, ci_high_day_bp=hi, p_raw=p,
                benchmark_cagr_pct=stats(f.benchmark)["cagr_pct"],
                paired_day_bp=1e4*diff.mean(), paired_lo_bp=dlo, paired_hi_bp=dhi,
                best_year=top, no_best_year_pct=100*compound(f.net[f.index.year != top]),
                no_best5_pct=100*compound(f.net.drop(f.net.nlargest(5).index)),
                positive_years=int((year > 0).sum()))
