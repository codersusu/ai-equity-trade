"""Purchasing power, dollar losses and censored recovery in published monthly aggregates.

All comparisons use integers with the published precision. No allocation, order,
investor return, daily projection or extrapolation of an unfinished recovery.
"""

import argparse
import json
from itertools import accumulate, groupby
from operator import mul
from statistics import median

from . import market_inputs as src
from .sources import digest, require

UNIT = 10_000


def products(values):
    require(all(v > 0 for v in values), "nonpositive gross factor")
    return list(accumulate(values, mul, initial=1))


def sign(x):
    return int(x > 0) - int(x < 0)


def rolling(dates, paths, cpi, h, stride=1):
    """h returns need h+1 levels. Integer division removes an exact product prefix."""
    require(h in (12, 120) and stride in (1, h) and len(dates) > h, "window")
    require(len(dates) == len(cpi) and all(len(p) == len(dates) for p in paths), "path lengths")
    years = h // 12
    base = UNIT**h
    fifty = base * 3**years // 2**years
    hundred = base * 2**years
    annual, real_annual, starts, signs, bills = [], [], [], [], []
    sensitivity = [0, 0, 0]
    high50 = high100 = 0
    for start in range(0, len(dates) - h, stride):
        end = start + h
        current, rf, lo, hi = (p[end] // p[start] for p in paths)
        require(0 < lo < current < hi, "rounding stress not ordered")
        real = current * cpi[start]
        cost = base * cpi[end]
        signs.append((sign(current - base), sign(real - cost)))
        bills.append(sign(current - rf))
        starts.append(start)
        annual.append(100 * ((current / base) ** (1 / years) - 1))
        real_annual.append(100 * ((real / cost) ** (1 / years) - 1))
        high50 += current >= fifty
        high100 += current >= hundred
        sensitivity[0] += lo <= base <= hi
        sensitivity[1] += lo * cpi[start] <= cost <= hi * cpi[start]
        sensitivity[2] += lo <= fifty <= hi
    n, r = zip(*signs)

    def range_pct(a):
        return [round(x, 6) for x in (min(a), median(a), max(a))]

    def endpoints(value):
        i = starts[annual.index(value)]
        return [dates[i + 1], dates[i + h]]

    result = {
        "n": len(starts),
        "nominal_annual_pct_min_median_max": range_pct(annual),
        "real_annual_pct_min_median_max": range_pct(real_annual),
        "worst_nominal_return_months": endpoints(min(annual)),
        "best_nominal_return_months": endpoints(max(annual)),
        "nominal_loss": n.count(-1),
        "nominal_flat": n.count(0),
        "real_loss": r.count(-1),
        "real_flat": r.count(0),
        "below_bill_product": bills.count(-1),
        "equal_bill_product": bills.count(0),
        "nominal_gain_real_loss": signs.count((1, -1)),
        "nominal_loss_real_gain": signs.count((-1, 1)),
        "different_nominal_real_sign": sum(a != b for a, b in signs),
        "different_nominal_excess_sign": sum(a != b for a, b in zip(n, bills)),
        "nominal_annualized_ge_50": high50,
        "nominal_annualized_ge_100": high100,
    }
    if h == 120:
        result["one_bp_stress_boundary_counts"] = dict(
            zip(("nominal_zero", "real_zero", "nominal_annualized_50"), sensitivity)
        )
    return result, signs


def drawdowns(dates, cumulative, deflator, december=False):
    """Evaluate levels at month ends or at the same initial level and each December.

    A censored episode is measured only through the final observed endpoint.
    Underwater time is elapsed months from the peak, not count of losing returns.
    """
    require(len(dates) == len(cumulative) == len(deflator) and len(dates) >= 2, "unaligned data")
    require(not december or dates[-1] % 100 == 12, "terminal December required")
    episodes, deep_flags = [], []
    peak = trough = 0
    low = (1, 1)

    def close(end, recovered):
        if peak == trough:
            return
        episodes.append(
            (
                low,
                {
                    "peak": dates[peak],
                    "trough": dates[trough],
                    "recovered": dates[end] if recovered else None,
                    "elapsed_months_to_trough": trough - peak,
                    "elapsed_months_to_recovery_or_end": end - peak,
                    "loss_pct": round(100 * ((low[1] - low[0]) / low[1]), 6),
                },
            )
        )

    for i in range(1, len(dates)):
        if december and dates[i] % 100 != 12:
            continue
        num = (cumulative[i] // cumulative[peak]) * deflator[peak]
        den = UNIT ** (i - peak) * deflator[i]
        deep_flags.append(5 * num <= 4 * den)
        if num >= den:
            close(i, True)
            peak = trough = i
            low = (1, 1)
        elif num * low[1] < den * low[0]:
            low = (num, den)
            trough = i
    close(len(dates) - 1, False)
    deepest, longest = None, None
    worst_n = worst_d = 1
    for (a, b), e in episodes:
        if a * worst_d < worst_n * b:
            worst_n, worst_d, deepest = a, b, e
        duration = "elapsed_months_to_recovery_or_end"
        if longest is None or e[duration] > longest[duration]:
            longest = e
    return {
        "deepest": deepest,
        "longest_observed": longest,
        "at_least_20pct_below_peak": sum(deep_flags),
        "endpoints_after_start": len(deep_flags),
        "unrecovered_at_end": bool(episodes and episodes[-1][1]["recovered"] is None),
    }, deep_flags


def analyze(series, levels, window):
    months = src.months(*window)
    dates = [src.preceding(months[0]), *months]
    cpi = [levels[d] for d in dates]
    market = [UNIT + series[d][0] for d in months]
    rf = [UNIT + series[d][1] for d in months]
    paths = [
        products(market),
        products(rf),
        products([x - 1 for x in market]),
        products([x + 1 for x in market]),
    ]
    twelve, _ = rolling(dates, paths, cpi, 12)
    ten, signs = rolling(dates, paths, cpi, 120)
    fixed, _ = rolling(dates, paths, cpi, 120, 120)
    result = {
        "return_months": len(months),
        "months_12": twelve,
        "months_120": ten,
        "disjoint_120": fixed,
    }
    stress = {}
    for key, deflator in (("nominal", [1] * len(dates)), ("real", cpi)):
        monthly, stress[key] = drawdowns(dates, paths[0], deflator)
        december, _ = drawdowns(dates, paths[0], deflator, december=True)
        a = (monthly["deepest"] or {}).get("loss_pct", 0)
        b = (december["deepest"] or {}).get("loss_pct", 0)
        require(a >= b, "restricting the observation dates raised maximum loss")
        result[key] = {
            "monthly": monthly,
            "december": december,
            "monthly_minus_december_loss_pp": round(a - b, 6),
        }
    return result, signs, stress


def joint(stresses):
    require(len(stresses) == 4, "four markets required")
    out = {}
    for key in ("nominal", "real"):
        marks = [s[key] for s in stresses]
        require(len(set(map(len, marks))) == 1 and marks[0], "joint window")
        totals = [sum(x) for x in zip(*marks)]
        out[key] = {
            "months_by_number_down_at_least_20pct": [totals.count(i) for i in range(5)],
            "longest_consecutive_all_four": max(
                (len(list(group)) for n, group in groupby(totals) if n == 4), default=0
            ),
        }
    return out


def audit(cpi_meta, fetch=False):
    hashes, cpi, markets = src.inputs(cpi_meta, fetch)
    common, flags = {}, []
    for region in src.REGIONS:
        common[region], _, stress = analyze(markets[region], cpi, src.COMMON)
        flags.append(stress)
    us = markets["US"]
    long, signs, _ = analyze(us, cpi, src.US)
    archive = {}
    for k in src.ARCHIVES:
        earlier = markets[k]
        other, old_signs, _ = analyze(earlier, cpi, src.US)
        require(earlier.keys() == us.keys() and len(old_signs) == len(signs), "vintage dates")
        archive[k] = {
            "repeated": other,
            "months_with_different_market": sum(us[m][0] != earlier[m][0] for m in us),
            "months_with_different_rf": sum(us[m][1] != earlier[m][1] for m in us),
            "changed_120_month_signs": {
                key: sum(x[i] != y[i] for x, y in zip(signs, old_signs))
                for i, key in enumerate(("nominal", "real"))
            },
        }
    return {
        "scope": "Published regional USD market aggregates, retrospective dollars and US purchasing power. Not investable prices, strategies or probability estimates.",
        "spec_sha256": digest(src.PLAN),
        "market_sha256": hashes,
        "sources": cpi_meta,
        "cpi_equal_months": len(cpi),
        "common": common,
        "simultaneous": joint(flags),
        "us_long": long,
        "us_vintage": archive,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="Fetch missing BLS and FRED files only"
    )
    ref = json.loads(src.RESULTS.read_bytes())
    require(digest(src.PLAN) == ref["spec_sha256"], "plan changed")
    result = audit(ref["sources"], parser.parse_args().fetch)
    require(result == ref, "market history checks changed")
    print("Verified 8 published market files, both CPI channels and all loss and recovery checks.")


if __name__ == "__main__":
    main()
