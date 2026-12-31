"""§44. Cash opportunity cost and monthly expenses on frozen return paths.

The overlay rescales the published net daily factors. It does not simulate
different share counts, interest tiers or a new signal. It never uses the
subsequent rate to decide which days to trade. No rates are live quotes.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from inputs import obtain
from retail import RATES
from scoring import OUT, publish

LONG_RATES = dict(file="DGS3MO-201412-202603.csv", bytes=46840,
    sha256="81581e5c908d683b74ebef2580fde833deaa55656d329bf05e468babf7abd746",
    url="https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS3MO&cosd=2014-12-01&coed=2026-03-31")
CREDIT_SHARES = (0, 50, 100)
CAPITAL = {"base": 30000., "stress_late": 30000., "10k": 10000.}
BILL = 99.


def data(download):
    def curve(src):
        frame = pd.read_csv(obtain(src, download), index_col=0, parse_dates=True)
        assert frame.index.is_unique and frame.index.is_monotonic_increasing
        return frame.DGS3MO

    rates, known = curve(LONG_RATES), curve(RATES)
    pd.testing.assert_series_equal(rates.loc[known.index[0]:], known)
    return rates


def accrual(dates, rates):
    """Credit each overnight to the *later* exchange session, including breaks."""
    if not (dates.is_unique and dates.is_monotonic_increasing and rates.index.is_unique
            and rates.index.is_monotonic_increasing):
        raise ValueError("Duplicate or unordered observation date")
    day = pd.Timedelta(days=1)
    nights = pd.date_range(dates[0], dates[-1], inclusive="left")
    prior = rates.dropna().reindex(nights-day, method="ffill")
    if prior.isna().any():
        raise ValueError("No previous rate")
    i = dates.searchsorted(nights, side="right")
    factors = {}
    for share in CREDIT_SHARES:
        one = np.ones(len(dates))
        np.multiply.at(one, i, 1+prior.to_numpy()*share/3650000.)
        factors[share] = one
    return factors


def roll(values, gross, principal, first):
    """A and B satisfy capital_after_monthly_f = A - B*f at every date."""
    gross = np.asarray(gross, dtype=float)
    seed = np.asarray(principal, dtype=float)
    first = np.asarray(first, dtype=bool)
    paths = (1+np.asarray(values))*gross[:, None]
    if not (len(paths) and first[0] and np.isfinite(paths).all() and (paths > 0).all()):
        raise ValueError("The initial fee and all positive daily factors are required")
    a = np.broadcast_to(seed, paths.shape[1]).copy()
    b = np.zeros_like(a)
    for mask, factors in zip(first, paths, strict=True):
        a *= factors
        b *= factors
        if mask:
            b += 1
    # Positive daily gross factors mean an exhausted path cannot recover
    # through returns alone. The terminal zero bound is also the survival cap.
    return a, b


def window(name, net, rates):
    dates = net.index
    gains = accrual(dates, rates)
    months = dates.to_period("M")
    first = ~months.duplicated()
    starts = np.flatnonzero(first)
    periods = []
    for i, stop in zip(starts, [*starts[1:], len(dates)], strict=True):
        k = dict(window=name, month=str(months[i]), sessions=stop-i, prior=dates[max(0, i-1)],
                 first=dates[i], last=dates[stop-1], nights=(dates[stop-1]-dates[max(0, i-1)]).days)
        for share in (50, 100):
            k[f"first_{share}"] = gains[share][i]
            k[f"rest_{share}"] = gains[share][i+1:stop].prod()
        periods.append(k)
    output = []
    for case, principal in CAPITAL.items():
        view = net.filter(regex="/"+case+"$")
        assert len(view.columns) == 42
        target = principal*gains[100].prod()
        for share in CREDIT_SHARES:
            a, b = roll(view.to_numpy(), gains[share], principal, first)
            for column, end, each in zip(view.columns, a, b, strict=True):
                value = end-each*BILL
                live = value > 0
                output.append(dict(window=name, rule=column.split("/")[0], scenario=case,
                    principal=int(principal), credit_pct=share, months=len(periods), days=len(net),
                    cash_earnings=target-principal, net_zero=end-principal, vs_cash_zero=end-target,
                    loss_per_dollar=each, fee_flat=(end-principal)/each, fee_vs_cash=(end-target)/each,
                    depleted_99=int(not live), net_99=(value-principal) if live else np.nan,
                    vs_cash_99=(value-target) if live else np.nan))
    return periods, output


def run(root=OUT, download=False):
    rates = data(download)
    periods, rows = [], []
    for name in ("develop", "validate", "test"):
        path = root/("test" if name == "test" else "validate")/name/"daily.csv.gz"
        frame = pd.read_csv(path, index_col="date", parse_dates=True, float_precision="round_trip")
        p, r = window(name, frame, rates)
        periods.extend(p)
        rows.extend(r)
    assert len(periods) == 135 and len(rows) == 1134
    publish(pd.DataFrame(periods), root/"test/cash_months.csv", precision="%.16g")
    publish(pd.DataFrame(rows), root/"test/cash_hurdles.csv", precision="%.13g")
    print("Computed", len(periods), "months and", len(rows), "fixed expense comparisons")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    cli.add_argument("--download", action="store_true")
    run(**vars(cli.parse_args()))
