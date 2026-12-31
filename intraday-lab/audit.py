"""Feed diagnostics only. None of these post-trade comparisons select orders."""
import numpy as np
import pandas as pd

from market import RAW, OUT, FUNDS, yahoo, spy_history, stock_history, screen_history


def compare(rows, name, dates, a, b):
    with np.errstate(divide="ignore", invalid="ignore"):
        bp = np.abs(a / b - 1) * 1e4
    for y in dates.year.unique():
        x = bp[dates.year == y]
        x = x[np.isfinite(x)]
        if len(x):
            rows.append(dict(check=name, year=y, pairs=len(x),
                             abs_median_bp=np.median(x), p95_bp=np.quantile(x, .95),
                             p99_bp=np.quantile(x, .99), above25=int((x > 25).sum()),
                             max_bp=x.max()))


def daily_checks(rows, cal, bars):
    d = yahoo(RAW / "SPY_1d.json").reindex(cal.dates)
    compare(rows, "A_open_vs_daily", cal.dates, bars.open[:, 0], d.open.values)
    compare(rows, "A_last_vs_daily", cal.dates, bars.close[:, -1], d.close.values)
    gaps = []
    for i in np.flatnonzero(cal.full & np.isnan(bars.open).any(1)):
        m = np.flatnonzero(~np.isfinite(bars.open[i])) + 570
        fmt = lambda x: f"{x//60:02d}:{x%60:02d}"
        gaps.append(dict(date=cal.dates[i].date(), missing=len(m),
                         first=fmt(m[0]), last=fmt(m[-1])))
    pd.DataFrame(gaps).to_csv(OUT / "spy_gaps.csv", index=False)


def overlap(rows, x, y, a, b):
    shared = x.dates.intersection(y.dates)
    i = x.dates.get_indexer(shared)
    j = y.dates.get_indexer(shared)
    compare(rows, "C_SPY_close_vs_A_same", shared, b.close[j], a.close[i])
    compare(rows, "C_SPY_close_vs_A_prev", shared, b.close[j, 1:], a.close[i, :-1])
    compare(rows, "C_SPY_close_vs_A_next", shared, b.close[j, :-1], a.close[i, 1:])
    amounts=[]
    for yr in shared.year.unique():
        z = shared.year == yr
        f = np.isfinite(b.close[j[z]]) & np.isfinite(a.close[i[z]])
        ratio=b.volume[j[z]][f].sum()/a.volume[i[z]][f].sum()
        print("matched C/A SPY volume ratio",yr,ratio)
        amounts.append(dict(year=yr,common_minutes=int(f.sum()),volume_C_over_A_pct=100*ratio))
    pd.DataFrame(amounts).to_csv(OUT/"volume_crosscheck.csv",index=False,float_format="%.8g")


def clock_checks(rows, screen, cal, bars):
    dates = screen.cal.dates.intersection(cal.dates)
    i = screen.cal.dates.get_indexer(dates)
    j = cal.dates.get_indexer(dates)
    # As-of observations, no more than 12 seconds old. Different offsets are
    # diagnostic time controls, not optimization of simulated fills.
    for s, frame in bars.items():
        t, p = screen.raw[s]
        base = screen.starts[i, None] + 60 * np.arange(2, 390)[None, :]
        for offset in [-1, 0, 1]:
            cutoff = base + offset * 60
            ix = np.searchsorted(t, cutoff, side="left") - 1
            keep = (ix >= 0) & (t[ix] >= cutoff - 12)
            val = np.where(keep, p[ix], np.nan)
            tag = "A" if len(cal.dates) > 1000 else "C"
            compare(rows, f"B_{s}_offset{offset:+d}_vs_{tag}", dates, val,
                    frame.close[j, 1:389])


def main():
    OUT.mkdir(exist_ok=True)
    a, abars, q1 = spy_history()
    c, cbars, q2 = stock_history()
    screen = screen_history()
    rows = []
    pd.DataFrame(q1+q2).to_csv(OUT/"minute_coverage.csv", index=False, float_format="%.4f")
    pd.DataFrame(screen.audit).to_csv(OUT/"screen_coverage.csv", index=False)
    daily_checks(rows, a, abars["SPY"])
    overlap(rows, a, c, abars["SPY"], cbars["SPY"])
    clock_checks(rows, screen, a, abars)
    clock_checks(rows, screen, c, {s: cbars[s] for s in FUNDS})
    for s in FUNDS:
        px = screen.prior(s, 389)
        close = screen.close[s]
        compare(rows, f"B_{s}_1559_vs_daily", screen.cal.dates, px, close)
    pd.DataFrame(rows).to_csv(OUT/"crosscheck.csv", index=False, float_format="%.5f")


if __name__ == "__main__":
    main()
