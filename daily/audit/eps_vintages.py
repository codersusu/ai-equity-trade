"""Two questions about EPS versions. No prediction, security selection or return path."""

import argparse
import hashlib
import json
from collections import Counter
from decimal import Decimal as D

from . import eps_frame as frame
from .sources import digest, require

STATUS = ("reversed", "tie_changed", "amount_only", "unchanged")
DIRECTION = ("down", "flat", "up")


def direction(now, then):
    return "down" if now < then else "up" if now > then else "flat"


def inspect(first, current, future=None):
    """Place only one value under a different vintage at a time."""
    anchor = current["comparative_eps"]
    if future is None:
        x, y = first["eps"], anchor
        a, b = first["shares"], current["comparative_shares"]
        old, new = direction(current["eps"], x), direction(current["eps"], y)
        amended = first["amended_flag"]
    else:
        x, y = current["eps"], future["comparative_eps"]
        a, b = current["shares"], future["comparative_shares"]
        old, new = direction(x, anchor), direction(y, anchor)
        amended = current["amended_flag"]
    if old != new:
        category = "tie_changed" if "flat" in (old, new) else "reversed"
    else:
        category = "amount_only" if x != y else "unchanged"
    complete = a is not None and b is not None and min(a, b) > 0
    return {
        "before": old,
        "after": new,
        "category": category,
        "beyond_one_cent": abs(x - y) > D(".01"),
        "denominator": ("different" if a != b else "same") if complete else "not_comparable",
        "original_flag": amended,
        "cik": current["cik"],
    }


def pairs(previous, current):
    counts = {
        "unique_current": len(current),
        "current_eps": 0,
        "both_current_columns": 0,
        "unique_previous": 0,
        "prior_original_eps": 0,
        "chronological_pairs": 0,
    }
    observations = []
    for cik, t in current.items():
        if t["eps"] is None:
            continue
        counts["current_eps"] += 1
        if t["comparative_eps"] is None:
            continue
        counts["both_current_columns"] += 1
        if cik not in previous:
            continue
        counts["unique_previous"] += 1
        prior = previous[cik]
        if prior["eps"] is None:
            continue
        counts["prior_original_eps"] += 1
        if prior["accepted"] >= t["accepted"]:
            continue
        observations.append((prior, t))
    counts["chronological_pairs"] = len(observations)
    return counts, observations


def triples(observations, later):
    counts = {
        "initial_pairs": len(observations),
        "unique_next": 0,
        "next_comparative": 0,
        "chronological_triples": 0,
    }
    selected = []
    for prior, t in observations:
        if t["cik"] not in later:
            continue
        counts["unique_next"] += 1
        new = later[t["cik"]]
        if new["comparative_eps"] is None:
            continue
        counts["next_comparative"] += 1
        if new["accepted"] <= t["accepted"]:
            continue
        selected.append((prior, t, new))
    counts["chronological_triples"] = len(selected)
    return counts, selected


def summary(rows):
    categories = Counter(v["category"] for v in rows)
    transitions = Counter((v["before"], v["after"]) for v in rows)
    denominators = Counter((v["category"] == "unchanged", v["denominator"]) for v in rows)
    return {
        "observations": len(rows),
        "different_issuers": len({v["cik"] for v in rows}),
        "changed_value": len(rows) - categories["unchanged"],
        "gap_above_one_cent": sum(v["beyond_one_cent"] for v in rows),
        "direction_changed": categories["reversed"] + categories["tie_changed"],
        "groups": {k: categories[k] for k in STATUS},
        "transitions": {k: {j: transitions[k, j] for j in DIRECTION} for k in DIRECTION},
        "share_count_association": {
            name: {
                field: denominators[unchanged, field]
                for field in ("same", "different", "not_comparable")
            }
            for name, unchanged in (("EPS_changed", False), ("EPS_unchanged", True))
        },
        "original_later_flagged_amended": sum(v["original_flag"] for v in rows),
    }


def rank(group):
    return hashlib.sha256(("R1-eps-vintage|" + group[1]["accession"]).encode("utf-8")).hexdigest()


def exact(row):
    return {k: str(v) if isinstance(v, D) else v for k, v in row.items()}


def choose(groups, leakage):
    full = []
    for case in groups:
        require(len(case) == (3 if leakage else 2), "comparison role")
        full.append((inspect(*case)["category"], case))
    out = {}
    for category in STATUS:
        if leakage and category == "unchanged":
            break
        pool = [case for key, case in full if key == category]
        if pool:
            selected = min(pool, key=rank)
            out[category] = {
                "count": len(pool),
                "rank": rank(selected),
                "rows": [exact(row) for row in selected],
                "transition": inspect(*selected),
            }
            if leakage:
                break
    return out


def evaluate(books):
    pool = {"contemporaneous": [], "later_overwrite": []}
    audits = {k: {} for k in pool}
    selected = {}
    for year in frame.YEARS[1:]:
        counts, paired = pairs(books[year - 1], books[year])
        stages = [("contemporaneous", counts, paired)]
        if year + 1 in frame.YEARS:
            stages.append(("later_overwrite", *triples(paired, books[year + 1])))
        for name, funnel, groups in stages:
            results = [inspect(*case) for case in groups]
            pool[name].extend(results)
            audits[name][str(year)] = {"coverage": funnel, **summary(results)}
            for code, choice in choose(groups, name == "later_overwrite").items():
                selected[f"{year}_{name}_{code}"] = choice
    for name, series in pool.items():
        audits[name]["pooled"] = summary(series)
    require(
        len(selected) <= 14 and sum(len(g["rows"]) for g in selected.values()) <= 30, "review cap"
    )
    return audits, selected


def audit(extra, fetch=False):
    require(tuple(json.loads(frame.PLAN.read_bytes())["years"]) == frame.YEARS, "years changed")
    files, old = frame.files(extra, fetch)
    books = {}
    coverage = {}
    for year, path in files.items():
        coverage[str(year)], books[year] = frame.load(path, year)
    results, chosen = evaluate(books)
    return {
        "spec_sha256": digest(frame.PLAN),
        "sources": extra,
        "reading_2019_sha256": old,
        "scope": "Filing observations, not independent securities. Rounded SEC labels. Later comparative figures are not available at the time of the earlier report. No forecast, price or performance.",
        "inputs_by_year": coverage,
        "comparisons": results,
        "selection_for_review": chosen,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Fetch missing FSD archives only")
    saved = json.loads(frame.REPORT.read_bytes())
    require(audit(saved["sources"], parser.parse_args().fetch) == saved, "EPS comparison changed")
    print("Verified four quarter archives, disclosure versions and stratified review list.")


if __name__ == "__main__":
    main()
