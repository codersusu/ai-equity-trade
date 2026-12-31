"""Re-express published Japan USD wealth at reference FX rates. No hedging simulation."""

import argparse
import json
from calendar import monthrange
from datetime import date
from fractions import Fraction
from math import prod, sqrt
from statistics import correlation, median, stdev

from . import market_inputs as src
from . import market_score as score
from . import sources
from . import yen_inputs as fx
from .reading_inputs import checked
from .sources import CACHE, MB, REFERENCE, ROOT, digest, require

PLAN = ROOT / "spec/yen_translation.json"
REPORT = ROOT / "evidence/yen_translation.json"
SPAN = {k: score.WINDOWS[k] for k in ("common", "early", "later")}


def translate(months, rates, japan_bp):
    """Gross factors (USD, JPY re-expression, currency), exact at source precision."""
    result = {}
    for m in months:
        old, new = rates[src.preceding(m)], rates[m]
        u = 1 + Fraction(japan_bp[m], 10_000)
        require(old > 0 and new > 0 and u > 0, "positive levels required")
        g, c = u * new / old, old / new
        require(g * c == u, "conversion failed")
        result[m] = (u, g, c)
    return result


def compare(x, y):
    """Compare gross factors against an absolute zero net return. Keep ties distinct."""
    require(len(x) == len(y) > 0, "unpaired returns")
    pairs = list(zip(x, y))
    return {
        "months": len(x),
        "positive_to_negative": sum(a > 1 > b for a, b in pairs),
        "negative_to_positive": sum(a < 1 < b for a, b in pairs),
        "zero_in_one_only": sum((a == 1) != (b == 1) for a, b in pairs),
        "sign_changed": sum((a > 1) != (b > 1) or (a < 1) != (b < 1) for a, b in pairs),
    }


def describe(gross, us, selected):
    x = [float(g - 1) for g in gross]
    nav = peak = 1.0
    loss = 0.0
    for r in x:
        nav *= 1 + r
        peak = max(nav, peak)
        loss = max(loss, 1 - nav / peak)
    return {
        "cagr_pct": 100 * (float(prod(gross)) ** (12 / len(x)) - 1),
        "vol_pct": 100 * sqrt(12) * stdev(x),
        "max_month_end_loss_pct": 100 * loss,
        "negative": sum(g < 1 for g in gross),
        "zero": sum(g == 1 for g in gross),
        "corr_us": correlation(x, us),
        "on_us_stress": {
            "count": len(selected),
            "negative": sum(gross[i] < 1 for i in selected),
            "positive": sum(gross[i] > 1 for i in selected),
            "median_pct": 100 * median([x[i] for i in selected]) if selected else None,
            "up_down_flat": "".join(
                "+" if gross[i] > 1 else "-" if gross[i] < 1 else "0" for i in selected
            ),
        },
    }


def window(records, ms, usa, stress):
    us = [usa[m] for m in ms]
    take = [i for i, m in enumerate(ms) if m in stress]
    raw = list(zip(*(records[m] for m in ms)))
    u, j, c = raw
    require(prod(u) == prod(j) * prod(c), "compounding failed")
    out = {
        k: describe(v, us, take)
        for k, v in zip(("published_usd", "translated_jpy", "currency_usd_per_yen"), raw)
    }
    out["interaction_pp"] = (
        out["translated_jpy"]["cagr_pct"] * out["currency_usd_per_yen"]["cagr_pct"] / 100
    )
    out["usd_to_yen"] = compare(u, j)
    out["stress_yyyymm"] = " ".join(str(ms[i]) for i in take)
    if 200811 in ms:
        out["november_2008_pct"] = {
            k: 100 * float(g - 1) for k, g in zip(("usd", "yen", "currency"), records[200811])
        }
    return out


def absolute_gap(gaps):
    bps = [10_000 * abs(float(g)) for g in gaps]
    return {
        "n": len(bps),
        "median_abs_bp": median(bps) if bps else None,
        "max_abs_bp": max(bps, default=None),
    }


def sensitivity(a, b, months):
    base, other = [[rows[m][1] for m in months] for rows in (a, b)]
    return {**compare(base, other), **absolute_gap(y - x for x, y in zip(base, other))}


def endpoint_gap(months, stamps, quotes):
    same = [m for m in months if stamps["fed"][m] == stamps["ecb"][m]]

    def diff(ms):
        return absolute_gap(quotes["ecb"][m] / quotes["fed"][m] - 1 for m in ms)

    return {
        "all": diff(months),
        "same_date": diff(same),
        "different_dates": diff(set(months) - set(same)),
    }


def coverage(rates, dates):
    ages = [
        (date(d.year, d.month, monthrange(d.year, d.month)[1]) - d).days for d in dates.values()
    ]
    return {
        "labels": len(rates),
        "no_quote": sum(v is None for v in rates.values()),
        "months": len(dates),
        "max_calendar_days_from_month_end": max(ages),
        "not_calendar_month_end": sum(a > 0 for a in ages),
    }


def read_markets(fetch):
    """Inherit the US stress dates exactly. Check they still follow the earlier rule."""
    anchor = json.loads(score.REPORT.read_bytes())
    primary = json.loads(REFERENCE.read_bytes())["sources"]
    hashes = {}
    markets = {}
    for name in ("US", "Japan"):
        k = src.key(name, "market")
        meta = primary[k]
        sha = hashes[k] = anchor["primary_sha256"][k]
        require(meta["url"] == sources.URLS[k] and meta["sha256"] == sha, "changed market source")
        if fetch and not (CACHE / "objects" / sha).exists():
            require(sources.fetch(k, CACHE)["sha256"] == sha, "changed market vintage")
        data = src.market(
            checked(meta, 2 * MB),
            "202610 CRSP" if name == "US" else "202610 Bloomberg",
            SPAN["common"],
        )
        markets[name] = {d: x[0] for d, x in data.items()}
    stress = set(map(int, anchor["us_lowest_13"]["negative_markets_per_month"]))
    require(
        stress == set(sorted(markets["US"], key=lambda d: (markets["US"][d], d))[:13]),
        "stress dates changed",
    )
    return hashes, markets, stress


def audit(meta, fetch=False):
    hashes, markets, stress = read_markets(fetch)
    require(set(meta) == set(fx.URLS), "wrong reference series")
    endpoints = {}
    report = {
        "plan_sha256": digest(PLAN),
        "market_score_sha256": digest(score.REPORT),
        "primary_sha256": hashes,
        "sources": meta,
        "clocks": {},
    }
    levels = {}
    translated = {}
    for source, parse in (("fed", fx.fed), ("ecb", fx.ecb)):
        with fx.local(source, meta[source], fetch).open(encoding="utf-8", newline="") as f:
            rates = parse(f)
        last, previous = fx.endpoints(rates, fx.FIRST[source], fx.LAST)
        for k, dates in [(source, last)] + (
            [("fed_previous", previous)] if source == "fed" else []
        ):
            endpoints[k] = dates
            levels[k] = {m: rates[d] for m, d in dates.items()}
            ranges = ["later"] if k == "ecb" else list(SPAN)
            row = report["clocks"][k] = {"coverage": coverage(rates, dates), "windows": {}}
            ms = src.months(*SPAN[ranges[0]])
            series = translated[k] = translate(ms, levels[k], markets["Japan"])
            for name in ranges:
                row["windows"][name] = window(
                    series, src.months(*SPAN[name]), markets["US"], stress
                )
            if k != "fed":
                row["versus_fed"] = sensitivity(translated["fed"], series, ms)
    dates = [src.preceding(SPAN["later"][0])] + src.months(*SPAN["later"])
    report["late_endpoints_ecb_vs_fed"] = endpoint_gap(dates, endpoints, levels)
    return score.clean(report)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fetch", action="store_true", help="retrieve missing fixed inputs")
    args = cli.parse_args()
    expected = json.loads(REPORT.read_bytes())
    require(audit(expected["sources"], args.fetch) == expected, "translation report changed")
    print("Verified historical Japan currency sensitivities and the unchanged US stress months.")


if __name__ == "__main__":
    main()
