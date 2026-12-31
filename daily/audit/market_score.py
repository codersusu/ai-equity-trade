"""Monthly measurement checks on previously recorded public USD market aggregates, through 2011."""

import argparse
import json
from itertools import combinations
from math import fsum, prod, sqrt
from statistics import correlation, mean, median, stdev

from . import market_horizons as h
from . import market_inputs as src
from . import sources
from .reading_inputs import checked
from .sources import CACHE, MB, REFERENCE, ROOT, digest, require

PLAN = ROOT / "spec/market_score.json"
REPORT = ROOT / "evidence/market_score.json"
WINDOWS = {
    "common": (199101, 201112),
    "early": (199101, 199912),
    "later": (200001, 201112),
    "us_whole_years": (192701, 201112),
}
U = h.UNIT


def ratio(a, b):
    return a / b if b else None


def tail_loss_bp(x, pct):
    """Mean loss over pct of the empirical mass. Take a fraction of the boundary row."""
    require(x and type(pct) is int and 0 < pct <= 100, "empty or invalid tail")
    order = sorted(x)
    mass = pct * len(order)
    n, remainder = divmod(mass, 100)
    total = 100 * sum(order[:n]) + (remainder * order[n] if remainder else 0)
    return -total / mass


def sharpe_check(excess):
    """Diagnostic variance of a sum of 12 stationary monthly excess returns."""
    require(len(excess) >= 12, "need 12 months")
    avg = mean(excess)
    plain = ratio(sqrt(12) * avg, stdev(excess))
    centered = [x - avg for x in excess]
    s = fsum(x * x for x in centered)
    if not s:
        return None, None
    weighted = fsum(
        (1 - k / 12) * fsum(a * b for a, b in zip(centered[k:], centered[:-k], strict=True)) / s
        for k in range(1, 12)
    )
    scale = 1 + 2 * weighted
    require(scale > 0, "invalid 12-month variance")
    return plain, plain / sqrt(scale)


def score(data, window):
    dates = src.months(*window)
    n = len(dates)
    require(n and dates[0] % 100 == 1 and dates[-1] % 100 == 12 and n % 12 == 0, "whole years only")
    market = [data[d][0] for d in dates]
    cash = [data[d][1] for d in dates]
    diff = [a - b for a, b in zip(market, cash, strict=True)]
    wealth = h.products([U + x for x in market])
    bills = h.products([U + x for x in cash])
    labels = [src.preceding(dates[0]), *dates]
    dd, _ = h.drawdowns(labels, wealth, [1] * (n + 1))
    episode = dd["deepest"]
    loss = 0
    if episode:
        i, j = (labels.index(episode[k]) for k in ("peak", "trough"))
        base = U ** (j - i)
        loss = 1 - prod(U + v for v in market[i:j]) / base
    terminal = wealth[-1] / U**n
    annual = terminal ** (12 / n) - 1
    years = {}
    for i in range(0, n, 12):
        y = dates[i] // 100
        years[y] = (prod(U + x for x in market[i : i + 12]), prod(U + x for x in cash[i : i + 12]))
    worst = min(years, key=lambda y: years[y][0])
    low = market.index(min(market))
    plain, adjusted = sharpe_check(diff)
    downside = sqrt(sum(min(0, x) ** 2 for x in diff) / n)
    return {
        "months": n,
        "cumulative_pct": 100 * (terminal - 1),
        "compound_annual_pct": 100 * annual,
        "bill_compound_annual_pct": 100 * ((bills[-1] / U**n) ** (12 / n) - 1),
        "annualized_market_vol_pct": sqrt(12) * stdev(market) / 100,
        "sharpe": plain,
        "serial_sensitivity": adjusted,
        "sortino": ratio(sqrt(12) * mean(diff), downside),
        "calmar": ratio(annual, loss),
        "monthly_peak_to_trough": episode,
        "worst_month": dates[low],
        "worst_month_pct": market[low] / 100,
        "monthly_es_loss_pct": {str(100 - k): tail_loss_bp(market, k) / 100 for k in (5, 1)},
        "worst_year": worst,
        "worst_year_pct": 100 * (years[worst][0] / U**12 - 1),
        "negative_years": sum(m < U**12 for m, b in years.values()),
        "below_bill_years": sum(m < b for m, b in years.values()),
        "annual_pct": {
            str(y): {"market": 100 * (m / U**12 - 1), "bill": 100 * (b / U**12 - 1)}
            for y, (m, b) in years.items()
        },
    }


def pairs(data, span):
    dates = src.months(*span)
    result = {}
    for a, b in combinations(src.REGIONS, 2):
        x = [data[a][d][0] for d in dates]
        y = [data[b][d][0] for d in dates]
        result[a + "__" + b] = {
            "months": len(dates),
            "different_rf": sum(data[a][d][1] != data[b][d][1] for d in dates),
            "correlation": correlation(x, y) if len(set(x)) > 1 and len(set(y)) > 1 else None,
            "both_negative": sum(i < 0 and j < 0 for i, j in zip(x, y, strict=True)),
        }
    return result


def joint(data):
    months = src.months(*WINDOWS["common"])
    selected = sorted(months, key=lambda d: (data["US"][d][0], d))[:13]
    totals = {str(d): sum(row[d][0] < 0 for row in data.values()) for d in selected}
    return {
        "rf_discrepancies_bp": {
            str(d): {k: row[d][1] for k, row in data.items()}
            for d in months
            if len({v[d][1] for v in data.values()}) > 1
        },
        "negative_markets_per_month": totals,
        "all_negative": sum(n == len(src.REGIONS) for n in totals.values()),
        "on_these_months": {
            region: {
                "negative": sum(row[d][0] < 0 for d in selected),
                "positive": sum(row[d][0] > 0 for d in selected),
                "median_market_pct": median(row[d][0] for d in selected) / 100,
            }
            for region, row in data.items()
        },
    }


def clean(row):
    if isinstance(row, dict):
        return {k: clean(v) for k, v in row.items()}
    return round(row, 6) if isinstance(row, float) else row


def audit(fetch=False):
    plan = json.loads(PLAN.read_bytes())
    require(plan["windows"] == {k: list(v) for k, v in WINDOWS.items()}, "time ranges changed")
    hashes = {}
    data = {}
    primary = json.loads(REFERENCE.read_bytes())["sources"]
    earlier = json.loads(src.RESULTS.read_bytes())
    for name in src.REGIONS:
        k = src.key(name, "market")
        meta = primary[k]
        sha = hashes[k] = meta["sha256"]
        require(
            meta["url"] == sources.URLS[k] and earlier["market_sha256"][k] == sha, "wrong input"
        )
        if fetch and not (CACHE / "objects" / sha).exists():
            require(sources.fetch(k, CACHE)["sha256"] == sha, "changed aggregate file")
        path = checked(meta, 2 * MB)
        data[name] = src.market(
            path,
            "202610 CRSP" if name == "US" else "202610 Bloomberg",
            WINDOWS["us_whole_years" if name == "US" else "common"],
        )
    summaries = {
        section: {
            k: score(rows, span)
            for k, rows in data.items()
            if section != "us_whole_years" or k == "US"
        }
        for section, span in WINDOWS.items()
    }
    for k, item in summaries["common"].items():
        require(
            item["monthly_peak_to_trough"] == earlier["common"][k]["nominal"]["monthly"]["deepest"],
            "different drawdown from previous check",
        )
    return clean(
        {
            "plan_sha256": digest(PLAN),
            "primary_sha256": hashes,
            "windows": summaries,
            "pairs": {k: pairs(data, span) for k, span in WINDOWS.items() if k != "us_whole_years"},
            "us_lowest_13": joint(data),
        }
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fetch", action="store_true", help="retrieve missing fixed inputs")
    args = cli.parse_args()
    require(
        audit(args.fetch) == json.loads(REPORT.read_bytes()), "market measurement report changed"
    )
    print("Verified published monthly market measurements and dependence diagnostics through 2011.")


if __name__ == "__main__":
    main()
