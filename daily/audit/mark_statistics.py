"""Descriptive statistics over reported marks, without weighting by number of series."""

from collections import Counter, defaultdict
from decimal import Decimal as D
from statistics import median

from .costs import BALANCES
from .mark_inputs import Mark
from .sources import require


def combine(marks):
    """Sum positions reported in the same filing. Do not mix FX conventions."""
    require(bool(marks), "empty mark group")
    rates = {x.rate for x in marks}
    rate = next(iter(rates)) if len(rates) == 1 else None
    return Mark(sum(v.units for v in marks), sum(v.usd for v in marks), rate)


def by_registrant(values):
    """Median by CIK, then median of CIKs; no assumption of independence."""
    per_cik = defaultdict(list)
    for cik, price in values:
        require(type(cik) is int and cik > 0 and price > 0, "missing CIK or price")
        per_cik[cik].append(price)
    return {k: median(x) for k, x in per_cik.items()}


def in_bp(observed, reference):
    require(reference > 0 and observed > 0, "invalid prices")
    return (observed - reference) * 10000 / reference


def middle(values):
    if not values:
        return None
    d = round(median(values), 4)
    return str(d if d else abs(d))


def deviations(pairs, *, usd=True):
    """One per matched issue. Counts above thresholds are strict and nested."""
    differences = [in_bp(px, ref) for px, ref in pairs]
    absolute = list(map(abs, differences))
    out = {
        "n": len(differences),
        "median_signed_bp": middle(differences),
        "median_abs_bp": middle(absolute),
        "abs_over_bp": {str(t): sum(x > t for x in absolute) for t in (5, 25, 100)},
    }
    if usd:
        out["one_share_classification_changes"] = {
            str(b): sum((px * 30 <= b) != (ref * 30 <= b) for px, ref in pairs) for b in BALANCES
        }
    return out


def compare_to_close(prices, close):
    return {
        "n": len(prices),
        "within_one_cent": sum(abs(x - close) <= D("0.01") for x in prices),
        "within_bp_inclusive": {
            str(t): sum(abs(in_bp(x, close)) <= t for x in prices) for t in (5, 25)
        },
        "median_abs_bp": middle([abs(in_bp(x, close)) for x in prices]),
    }


def representatives(observations, filings):
    """Input keys are (accession, security, currency); no cross-currency averaging."""
    groups = defaultdict(list)
    for (acc, asset, cc), mark in observations.items():
        groups[asset, cc].append((filings[acc].cik, acc, mark))
    output = {}
    for key, rows in groups.items():
        estimates = by_registrant([(c, m.price) for c, _, m in rows])
        center = median(estimates.values())
        local = by_registrant(
            [(c, m.in_local_units) for c, _, m in rows if m.in_local_units is not None]
        )
        chosen = min(rows, key=lambda x: (abs(x[2].price - center), x[1]))
        output[key] = {
            "n_reports": len(rows),
            "n_ciks": len(estimates),
            "n_local_ciks": len(local),
            "median": center,
            "local_median": median(local.values()) if local else None,
            "representative": chosen[1],
        }
    return output


def canadian_comparison(positions, bases, filings):
    centers = representatives(positions, filings)
    report = {}
    for cc in ("CAD", "USD"):
        selected = {k: v for (k, c), v in centers.items() if c == cc}
        records = [acc for acc, k, c in positions if c == cc]
        report[cc] = {
            "reports": len(set(records)),
            "registrants": len({filings[acc].cik for acc in records}),
            "filing_instrument_pairs": len(records),
            "coverage_by_registrants": {
                str(t): sum(v["n_ciks"] >= t for v in selected.values()) for t in (1, 3)
            },
            "all": deviations([(v["median"], bases[k].mark.price) for k, v in selected.items()]),
            "at_least_three": deviations(
                [
                    (v["median"], bases[k].mark.price)
                    for k, v in selected.items()
                    if v["n_ciks"] >= 3
                ]
            ),
        }
        if cc == "CAD":
            local = [
                (v["local_median"], bases[k].mark.in_local_units)
                for k, v in selected.items()
                if v["local_median"] is not None
            ]
            report[cc]["local_currency"] = deviations(local, usd=False)
    paired = {s for s, c in centers if (s, "CAD") in centers and (s, "USD") in centers}
    pairs = [(centers[s, "USD"]["median"], centers[s, "CAD"]["median"]) for s in paired]
    report["usd_versus_cad_on_same_security"] = deviations(pairs)
    report["same_security_at_least_three_each"] = deviations(
        [
            (centers[s, "USD"]["median"], centers[s, "CAD"]["median"])
            for s in paired
            if min(centers[s, c]["n_ciks"] for c in ("CAD", "USD")) >= 3
        ]
    )
    report["issue_partition"] = dict(
        Counter(
            "/".join(c for c in ("CAD", "USD") if (k, c) in centers) or "no_mark" for k in bases
        )
    )
    return report, centers


def us_comparison(observations, closes, filings):
    report = {}
    choices = {}
    for d, sym in sorted(closes):
        values = {
            (filings[acc].cik, acc): mark.price
            for (acc, s, cc), mark in observations.items()
            if filings[acc].date == d and s == sym and cc == "USD"
        }
        ref = closes[d, sym]
        grouped = by_registrant([(cik, p) for (cik, _), p in values.items()])
        report[f"{d}_{sym}"] = {
            "filings": compare_to_close(values.values(), ref),
            "registrants": compare_to_close(grouped.values(), ref),
        }
        for (_, acc), p in values.items():
            priority = (-abs(in_bp(p, ref)), d, acc)
            if sym not in choices or priority < choices[sym]:
                choices[sym] = priority
    return report, choices


def canadian_cases(centers, bases):
    """Max absolute issue-level gaps. USD-CAD uses the CAD median as denominator."""
    results = {}
    for c in ("CAD", "USD"):
        selected = [k for k, cc in centers if cc == c]
        if not selected:
            continue

        def error(k, c=c):
            return abs(in_bp(centers[k, c]["median"], bases[k].mark.price))

        worst = min(selected, key=lambda k: (-error(k), k))
        results["max_" + c] = [(centers[worst, c]["representative"], worst, c)]
    paired = sorted(k for k in bases if (k, "CAD") in centers and (k, "USD") in centers)
    if paired:

        def delta(k):
            return abs(in_bp(centers[k, "USD"]["median"], centers[k, "CAD"]["median"]))

        biggest = min(paired, key=lambda k: (-delta(k), k))
        results["max_pair"] = [
            (centers[biggest, c]["representative"], biggest, c) for c in ("CAD", "USD")
        ]
    largest = sorted(paired, key=lambda k: (-bases[k].mark.usd, k))[:3]
    return results, largest


def orientation(rate, reference):
    """Treat the reference as CAD per USD. Use no price data to classify the field."""
    require(reference > 0, "missing CAD benchmark")
    if rate is None:
        return "missing", None
    require(rate > 0, "nonpositive exchange rate")
    direct = abs(in_bp(rate, reference)) <= 100
    inverse = abs(in_bp(1 / rate, reference)) <= 100
    if direct and inverse:
        return "ambiguous", None
    if direct:
        return "direct", rate
    if inverse:
        return "inverse", 1 / rate
    return "neither", None


def fx_check(positions, bases, filings, reference):
    groups = {k: [] for k in ("direct", "inverse", "neither", "ambiguous", "missing")}
    low = []
    normalized = {}
    for key, m in positions.items():
        a, k, c = key
        if c != "CAD":
            continue
        category, rate = orientation(m.rate, reference)
        groups[category].append((a, k, m.rate))
        normalized[key] = Mark(m.units, m.usd, rate)
        if m.rate is not None and m.rate < 1:
            low.append((a, m, bases[k].mark.in_local_units))
    counts = {
        g: {
            "n": len(v),
            "filings": len({a for a, _, _ in v}),
            "registrants": len({filings[a].cik for a, _, _ in v}),
            "issues": len({k for _, k, _ in v}),
            "distinct_rates": len({r for _, _, r in v if r is not None}),
        }
        for g, v in groups.items()
    }
    checks = sorted({a for a, _, _ in low})
    norm, _ = canadian_comparison(normalized, bases, filings)
    return {
        "boc_cad_per_usd": str(reference),
        "orientations_within_1_percent": counts,
        "rate_below_one_multiply": deviations(
            [(m.price * m.rate, px) for _, m, px in low], usd=False
        ),
        "rate_below_one_divide": deviations(
            [(m.price / m.rate, px) for _, m, px in low], usd=False
        ),
        "diagnostic_normalized_local_currency": norm["CAD"]["local_currency"],
    }, {checks[0], checks[-1]} if checks else set()
