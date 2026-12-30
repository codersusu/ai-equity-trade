"""Descriptive only. Post-holdout transfer test and sensitivity, see PLAN.md."""
import numpy as np
import pandas as pd
import minute
import metrics
import sources

VERSION = "3c95880f5b9977f84e042a4076b96669f2f8f895"
EXTRA = {
    "file": "qqq_sip.parquet", "scope": "bytes",
    "sha256": "65058e81354645b79c4990f004e1d19ad586a9f28634cbfdf983135d855f8a96",
    "url": f"https://raw.githubusercontent.com/ramires666/rtharb/{VERSION}/data_cache/QQQ_1m.parquet"
}


def transfer():
    path = sources.CACHE / EXTRA["file"]
    if not path.exists():
        sources._download(EXTRA, path)
    sources._check(path, EXTRA)
    df = pd.read_parquet(path, columns=minute.FIELDS)
    df.index = df.index.tz_convert("America/New_York").tz_localize(None).rename("timestamp")
    dates, bars, audit, gaps = minute.prepare(
        "QQQ", 1, "2024-08-22", "2026-08-21", df.reset_index())
    dates = dates[dates >= "2024-10-01"]
    rows = []
    for rule, active in minute.signals(bars, 1).items():
        win = minute.window(bars, rule, 1)
        f = minute.fixed(win, active, dates, 4)
        f.to_csv(sources.CACHE / "ledgers" / f"QQQ_{rule}_transfer.csv", index_label="date")
        for period, group in [("all", f), *f.groupby(f.index.year)]:
            rows.append(dict(ticker="QQQ", rule=rule, year=period, **metrics.summary(group),
                             stress_pct=100*metrics.compound(group.stress),
                             best_date=group.net.idxmax().date(), best_pct=100*group.net.max(),
                             no_best_pct=100*metrics.compound(group.net.drop(group.net.idxmax())),
                             no_best5_pct=100*metrics.compound(group.net.drop(group.net.nlargest(5).index)),
                             incomplete_days=int(gaps.index.isin(group.index).sum())))
    print("Transfer source (including warmup)", audit)
    return rows


def randomly_missed(x):
    """Fixed fraction removed without replacement, conditional on observed return path."""
    rng = np.random.default_rng(metrics.SEED)
    values = np.log1p(x.to_numpy())
    k = int(np.ceil(len(x) / 10))
    idx = np.argpartition(rng.random((10000, len(values))), k-1, axis=1)[:, :k]
    paths = np.expm1(values.sum() - values[idx].sum(axis=1))*100
    return dict(zip(["miss_p05_pct", "miss_median_pct", "miss_p95_pct"],
                    np.quantile(paths, [.05, .50, .95])))


def tail_days():
    main = pd.read_csv(sources.RESULTS / "holdout.csv")
    rows = []
    for row in main.itertuples():
        stem = f"{row.ticker}_{row.rule}_holdout.csv"
        f = pd.read_csv(sources.CACHE / "ledgers" / stem, index_col="date")
        np.testing.assert_allclose(metrics.compound(f.net)*100, row.total_pct, atol=1e-6)
        top = f.net.nlargest(5)
        entry = dict(ticker=row.ticker, rule=row.rule, total_pct=row.total_pct,
                     no_best_pct=100*metrics.compound(f.net.drop(top.index[:1])),
                     no_best5_pct=row.no_best5_pct)
        for i, (date, value) in enumerate(top.items(), 1):
            entry[f"date_{i}"] = date
            entry[f"day_{i}_pct"] = 100*value
        if row.ticker == "SPY" and row.rule in minute.RULES:
            entry.update(randomly_missed(f.net[f.trade]))
        rows.append(entry)
    return rows


if __name__ == "__main__":
    for name, result in [("tail_days", tail_days()), ("transfer", transfer())]:
        pd.DataFrame(result).to_csv(sources.RESULTS / f"{name}.csv",
                                    index=False, float_format="%.9g")
