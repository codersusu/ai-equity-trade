"""Separate growth measured across filing vintages from a lease-line sensitivity."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from fractions import Fraction
from statistics import median

from . import asset_frame as frame
from .asset_frame import ASSETS, LEASE
from .profitability import RANGES
from .sources import digest, require

YEARS = (2018, 2019, 2020)
GROUPS = ("endpoint_flip", "endpoint_same", "no_usable_line", "both_flip")


def usable(a):
    return a is not None and a > 0


def lease(r, prefix=""):
    a, b = r[prefix + ASSETS], r[prefix + LEASE]
    if b is None:
        return "unavailable"
    if b < 0:
        return "negative"
    if not usable(a):
        return "no_total"
    if b >= a:
        return "at_or_above_total"
    return "positive" if b else "zero"


def valid(r):
    return usable(r[ASSETS]) and usable(r["prior_" + ASSETS])


def amount(x):
    return None if x is None else Fraction(x)


def compare(r, earlier):
    """Apply three distinct counterfactuals, never imputing a lease."""
    require(valid(r), "two positive total assets required")
    a, b = amount(r[ASSETS]), amount(r["prior_" + ASSETS])
    line, before = lease(r), lease(r, "prior_")
    now = amount(r[LEASE]) if line in {"positive", "zero"} else None
    prior = amount(r["prior_" + LEASE]) if before in {"positive", "zero"} else None
    first = None
    matched = "no_prior_filing"
    if earlier is not None:
        require(r["cik"] == earlier["cik"], "different CIK")
        if earlier["accepted"] >= r["accepted"]:
            matched = "not_earlier"
        elif not usable(earlier[ASSETS]):
            matched = "prior_total_missing_or_nonpositive"
        else:
            matched = "paired"
            first = amount(earlier[ASSETS])
    change = a / b - 1
    endpoint = (a - now) / b - 1 if now is not None else None
    both = (a - now) / (b - prior) - 1 if now is not None and prior is not None else None
    return {
        "r": r,
        "as_shown": change,
        "original": a / first - 1 if first is not None else None,
        "revision": b / first - 1 if first is not None else None,
        "link": matched,
        "current_line": line,
        "previous_line": before,
        "share": now / a if now is not None else None,
        "endpoint": endpoint,
        "symmetric": both,
    }


def pct(x):
    return None if x is None else round(float(100 * x), 5)


def center(values):
    z = list(values)
    return pct(median(z)) if z else None


def differences(xs, key):
    """Compare exactly, then round the summary for readers. Percentage point units."""
    records = [(x["as_shown"], x[key]) for x in xs if x[key] is not None]
    return {
        "observations": len(records),
        "as_shown_median_pct": center(a for a, _ in records),
        "alternative_median_pct": center(b for _, b in records),
        "alternative_minus_as_shown_median_pp": center(b - a for a, b in records),
        "changed_value": sum(a != b for a, b in records),
        "up_to_down": sum(a > 0 > b for a, b in records),
        "down_to_up": sum(a < 0 < b for a, b in records),
        "flat_changed": sum((a == 0) != (b == 0) for a, b in records),
        "still_flat": sum(a == b == 0 for a, b in records),
    }


def endpoints(xs):
    stats = differences(xs, "endpoint")
    require(stats["observations"] == len(xs) and stats["down_to_up"] == 0, "direction error")
    return {**stats, "median_lease_over_ending_assets_pct": center(x["share"] for x in xs)}


def counts(xs, field):
    return dict(Counter(x[field] for x in xs))


def summarize(xs):
    positive = [x for x in xs if x["current_line"] == "positive"]
    missing_before = [x for x in positive if x["previous_line"] not in {"positive", "zero"}]
    return {
        "comparable": len(xs),
        "as_shown_median_pct": center(x["as_shown"] for x in xs),
        "current_lease": counts(xs, "current_line"),
        "prior_lease": counts(xs, "previous_line"),
        "original_links": counts(xs, "link"),
        "using_earlier_original": {
            **differences(xs, "original"),
            "comparative_difference_over_100bp_of_original": sum(
                x["revision"] is not None and abs(x["revision"]) > Fraction(1, 100) for x in xs
            ),
        },
        "ending_only_positive": endpoints(positive),
        "ending_only_positive_without_prior_line": endpoints(missing_before),
        "two_explicit_lines": differences(xs, "symmetric"),
    }


def stratum(year, x):
    if year == 2019:
        if x["endpoint"] is None:
            return GROUPS[2]
        if x["current_line"] == "positive":
            if x["as_shown"] > 0 > x["endpoint"]:
                return GROUPS[0]
            if x["as_shown"] * x["endpoint"] > 0:
                return GROUPS[1]
    if year == 2020 and x["symmetric"] is not None and x["as_shown"] * x["symmetric"] < 0:
        return GROUPS[3]
    return None


def select(windows):
    strata = {k: [] for k in GROUPS}
    for year, items in windows.items():
        for x in items.values():
            group = stratum(year, x)
            if group is None:
                continue
            r = x["r"]
            code = hashlib.sha256(("R1-asset-v1|" + r["adsh"]).encode()).hexdigest()
            strata[group].append((code, year, r))
    cases = {}
    for group, rows in strata.items():
        for key, year, r in sorted(rows)[:4]:
            acc = r["adsh"]
            require(acc not in cases, "repeated review accession")
            cases[acc] = {
                "group": group,
                "digest": key,
                "year": year,
                "cik": r["cik"],
                "accepted": r["accepted"].isoformat(),
                "amounts": {
                    p + tag: None if r[p + tag] is None else format(r[p + tag], "f")
                    for tag in frame.TAGS
                    for p in ("", "prior_")
                },
            }
    return {"strata": {k: len(v) for k, v in strata.items()}, "accessions": cases}


def evaluate(books):
    flows = {}
    windows = {}
    for year in YEARS:
        current = books[year]
        rows = list(current.values())
        windows[year] = {
            cik: compare(r, books[year - 1].get(cik)) for cik, r in current.items() if valid(r)
        }
        total = sum(usable(r[ASSETS]) for r in rows)
        flows[str(year)] = {
            "unique_filers": len(rows),
            "positive_ending_total": total,
            "positive_ending_missing_comparative": total - len(windows[year]),
            "nonpositive_ending": sum(r[ASSETS] is not None and r[ASSETS] <= 0 for r in rows),
            "lease_all_end": dict(Counter(lease(r) for r in rows)),
            "lease_all_previous": dict(Counter(lease(r, "prior_") for r in rows)),
            **summarize(list(windows[year].values())),
        }
    repeated = set.intersection(*(set(xs) for xs in windows.values()))
    panel = {str(y): summarize([xs[k] for k in repeated]) for y, xs in windows.items()}
    industries = {
        f"{i:04d}-{j:04d}": summarize(
            [x for x in windows[2019].values() if i <= x["r"]["sic"] <= j]
        )
        for i, j in RANGES
    }
    require(sum(s["comparable"] for s in industries.values()) == len(windows[2019]), "SIC coverage")
    return {
        "year": flows,
        "common_filers_three_windows": panel,
        "by_sic_2019": industries,
        "review": select(windows),
    }


def audit(sources, fetch=False):
    hashes, paths = frame.files(sources, fetch)
    reports, books = {}, {}
    for year, path in paths.items():
        reports[str(year)], books[year] = frame.load(path, year)
    return {
        "scope_sha256": digest(frame.PLAN),
        "sources": sources,
        "primary_sha256": hashes,
        "caution": "Issuer filings, rounded fiscal labels. A missing line is not zero. Removing ROU is a sensitivity, not a reconstruction of prior GAAP or evidence of causation. No prices.",
        "inputs": reports,
        **evaluate(books),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Fetch missing SEC archives")
    saved = json.loads(frame.REPORT.read_bytes())
    require(
        audit(saved["sources"], parser.parse_args().fetch) == saved, "annual asset check changed"
    )
    print("Verified four SEC filing quarters, three growth comparisons and the review list.")


if __name__ == "__main__":
    main()
