"""Calendar-time inference. Include inactive and partially observed sessions."""
import math
import numpy as np

SEED = 20261230
B = 20_000
BLOCKS = (5, 20, 60)


def compounds(r):
    return float(np.expm1(np.log1p(r).sum()))


def performance(r):
    x = np.asarray(r, dtype=float)
    if not len(x) or not np.isfinite(x).all() or x.min() <= -1:
        raise ValueError("Invalid daily returns")
    wealth = np.r_[1., np.cumprod(1+x)]
    draw = (wealth/np.maximum.accumulate(wealth)-1).min()
    sd = x.std(ddof=1) if len(x) > 1 else 0
    return dict(days=len(x), total_pct=100*compounds(x),
                cagr_pct=100*np.expm1(np.log1p(x).mean()*252),
                mean_day_bp=1e4*x.mean(), sharpe=np.sqrt(252)*x.mean()/sd if sd else np.nan,
                max_dd_pct=draw*100, worst_day_pct=x.min()*100, best_day_pct=x.max()*100)


def summarize(ledger):
    t, d = ledger.trades, ledger.daily
    n = len(t)
    result = performance(d.ret)
    result.update(signals=int(d.orders.sum()), missed=len(ledger.missed), trades=n,
                  active=int((d.fills > 0).sum()), unresolved=int(t.outage.sum()) if n else 0,
                  gross_bp=t.gross_bp.mean() if n else np.nan,
                  net_bp=t.net_bp.mean() if n else np.nan,
                  win_pct=100*(t.net_bp > 0).mean() if n else np.nan,
                  mean_exposure_pct=100*d.exposure.mean())
    return result


def circular(r, block=20, reps=B):
    """Circular moving blocks, exact-length samples, no giant index cube.

    Equal n and block lengths use identical draws to facilitate paired checks.
    Sum each block using prefix sums; only the last block can be truncated.
    """
    x = np.asarray(r, float)
    n = len(x)
    block = min(block, n)
    if np.ptp(x) < 1e-14:
        return dict(low_bp=1e4*x.mean(), high_bp=1e4*x.mean(), p=1.)
    rng = np.random.default_rng([SEED, n, block])
    chunks = math.ceil(n / block)
    end = n - (chunks-1)*block
    cumulative = np.r_[0., np.cumsum(np.tile(x, 2))]
    offsets = np.arange(n)
    sums = cumulative[offsets+block]-cumulative[offsets]
    remainder = cumulative[offsets+end]-cumulative[offsets]
    means = np.empty(reps)
    for begin in range(0, reps, 1024):
        rows = min(1024, reps-begin)
        i = rng.integers(n, size=(rows, chunks))
        means[begin:begin+rows] = (sums[i[:, :-1]].sum(1) + remainder[i[:, -1]]) / n
    lo, hi = np.quantile(means, [.025, .975])
    p = (1 + (means-x.mean() >= x.mean()-1e-15).sum())/(reps+1)
    return dict(low_bp=lo*1e4, high_bp=hi*1e4, p=p)


def holm(p):
    p = np.asarray(p, float)
    assert np.isfinite(p).all() and (0 <= p).all() and (p <= 1).all()
    order = np.argsort(p)
    adjusted = np.empty_like(p)
    adjusted[order] = np.minimum(1, np.maximum.accumulate(p[order]*np.arange(len(p), 0, -1)))
    return adjusted


def concentration(ledger):
    d = ledger.daily
    active = d[d.fills > 0].ret
    r = d.ret
    year = r.groupby(r.index.year).apply(lambda x: compounds(x.to_numpy()))
    best = year.idxmax()
    z = dict(best_year=best, best_year_pct=year.max()*100, positive_years=int((year>0).sum()),
             years=len(year), ex_best_year_pct=compounds(r[r.index.year != best])*100
             if len(year)>1 else np.nan, ex_top_day_pct=compounds(r.drop(r.nlargest(1).index))*100,
             ex_top5_pct=compounds(r.drop(r.nlargest(5).index))*100)
    if len(active):
        k = math.ceil(len(active)*.05)
        rng = np.random.default_rng(SEED)
        log = np.log1p(active.to_numpy())
        selected = np.array([log[rng.choice(len(log), k, replace=False)].sum()
                             for _ in range(5000)])
        q = np.expm1(log.sum()-np.quantile(selected, [.95, .5, .05]))*100
        z.update(miss_n=k, miss_p05_pct=q[0], miss_p50_pct=q[1], miss_p95_pct=q[2],
                 miss_best_pct=compounds(active.drop(active.nlargest(k).index))*100)
    return z
