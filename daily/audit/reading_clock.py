"""Would a faster reading of an 8-K change a daily, weekly or monthly review date?

All times are SEC receipts. Do not equate these with the time a user or system
was actually informed. No measured latency, forecasting or price observation.
"""

from __future__ import annotations

import argparse
import json
from bisect import bisect_left
from collections import Counter
from datetime import datetime, time
from itertools import pairwise
from statistics import median

from . import cadence, calendars, filings
from .reading_inputs import SAMPLE, checked
from .reading_score import RESULTS
from .sources import (
    CACHE,
    MB,
    REFERENCE,
    ROOT,
    URLS,
    digest,
    filing_index,
    require,
    save_json,
)

PLAN = ROOT / "spec" / "reading_clock.json"
REPORT = ROOT / "evidence" / "reading_clock.json"


def timeline(days, cut):
    require(len(days) > 1 and days == sorted(set(days)), "calendar sequence")
    series = {}
    for mode in cadence.MODES:
        series[mode] = [
            (datetime.combine(prior, cut, calendars.NY), d)
            for prior, d in pairwise(days)
            if cadence.time_keys(prior, d)[mode]
        ]
    return series


def potential(sequence, accepted):
    require(accepted.utcoffset() is not None, "naive receipt time")
    i = bisect_left([s[0] for s in sequence], accepted)
    return sequence[i][1] if i < len(sequence) else None


def compare_pair(exhibit, quarterly, series):
    def order(a, b):
        if a is None or b is None:
            return "unknown"
        return "8k_first" if a < b else ("10q_first" if b < a else "tie")

    comparison = {"received": order(exhibit, quarterly)}
    next_days = {}
    for cutoff, plans in series.items():
        next_days[cutoff] = {}
        for mode, events in plans.items():
            a = potential(events, exhibit) if exhibit else None
            b = potential(events, quarterly) if quarterly else None
            comparison[f"{cutoff}_{mode}"] = order(a, b)
            next_days[cutoff][mode] = [x.isoformat() if x else None for x in (a, b)]
    return comparison, next_days


def summary(pairs):
    counts = {}
    for kind in sorted({k for r in pairs for k in r["timing"]}):
        tally = Counter(r["timing"][kind] for r in pairs)
        counts[kind] = {v: tally[v] for v in ("8k_first", "tie", "10q_first", "unknown")}
    delta = [r["seconds_to_10q_from_8k"] for r in pairs if r["seconds_to_10q_from_8k"] is not None]
    return {
        "cases": len(pairs),
        "seconds_to_10q_min_median_max": [min(delta), median(delta), max(delta)] if delta else None,
        "comparison": counts,
    }


def evaluate(indices, fetch=False, cache=CACHE):
    plan = json.loads(PLAN.read_bytes())
    sample = json.loads(SAMPLE.read_bytes())
    labels = json.loads(RESULTS.read_bytes())
    calendar = json.loads(REFERENCE.read_bytes())["sources"]["cal_XNYS"]
    require(calendar["url"] == URLS["cal_XNYS"], "expected pinned XNYS")
    # The calendar already belongs to the main archive. No outcome data.
    days = sorted(calendars.verify_us(calendars.sessions(checked(calendar, 12 * MB, fetch, cache))))
    series = {cut: timeline(days, time.fromisoformat(cut)) for cut in plan["cuts_et"]}
    labelled = {k: r for k, r in labels["cases"].items() if r["reference"]["status"] == "labelled"}
    require(set(indices) == set(labelled), "different case selection")
    pairs = {}
    for k, outcomes in labelled.items():
        rec = sample["cases"][k]
        original = rec["filing"]
        acc = original["accession"]
        qacc = outcomes["reference"]["10q"]
        base = filing_index(original["cik"], acc)
        require(rec["index"]["url"] in {base, base[:-1]}, "wrong 8-K")
        release = filings.accepted(checked(rec["index"], 2 * MB, fetch, cache), acc)
        q = None
        if "index" in indices[k]:
            meta = indices[k]["index"]
            url = filing_index(original["cik"], qacc)
            require(meta["url"] in {url, url[:-1]}, "wrong 10-Q")
            q = filings.accepted(checked(meta, 2 * MB, fetch, cache), qacc)
            require(q.year == 2019 and q.month in {7, 8, 9}, "unexpected 10-Q receipt")
        else:
            require(indices[k].get("failures"), "missing clock without recorded failure")
        require(release.year == 2019 and release.month in {7, 8}, "unexpected release receipt")
        comparison, obs = compare_pair(release, q, series)
        pairs[k] = {
            "8k_accepted_et": release.isoformat(),
            "10q_accepted_et": q.isoformat() if q else None,
            "seconds_to_10q_from_8k": int((q - release).total_seconds()) if q else None,
            "next_dates_by_cut_8k_then_10q": obs,
            "timing": comparison,
        }
    return {
        "clock_plan_sha256": digest(PLAN),
        "calendar_sha256": calendar["sha256"],
        "reading_sample_sha256": digest(SAMPLE),
        "reading_results_sha256": digest(RESULTS),
        "indices": indices,
        "cases": pairs,
        "all_labelled": summary(list(pairs.values())),
        "assistant_exact_only": summary(
            [r for k, r in pairs.items() if labelled[k]["assistant"]["outcome"] == "correct"]
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="retrieve missing historical documents"
    )
    args = parser.parse_args()
    saved = json.loads(REPORT.read_bytes())
    observed = evaluate(saved["indices"], args.fetch)
    save_json(CACHE / "reading_clock.json", observed)
    require(observed == saved, "timing diagnostic changed")
    print(json.dumps({k: observed[k] for k in ("all_labelled", "assistant_exact_only")}, indent=2))


if __name__ == "__main__":
    main()
