"""Reproduce the two SEC prospectus samples, summary statistics and original filing checks."""

import argparse
import json

from .horizon_filings import case_inputs, getter
from .horizon_inputs import ARCHIVES, PLAN, RESULTS, SCREENS, URL, sample
from .horizon_review import inspect, labels
from .horizon_stats import additional, comparison, request_cases
from .sources import MB, digest, require

OUTLIERS = PLAN.with_name("fund_horizons_outliers.json")


def protocols():
    plan = json.loads(PLAN.read_bytes())
    for year in ARCHIVES:
        require(plan["sources"][year] == URL + year + "_rr1.zip", "changed RR archive")
    for p in (SCREENS, OUTLIERS):
        require(json.loads(p.read_bytes())["follows"] == plan["id"], "mislinked plan")
    return {p.name: digest(p) for p in (PLAN, SCREENS, OUTLIERS)}


def audit(meta, fetch=False):
    spec = protocols()
    get, used = getter(meta, fetch)
    archives = {}
    roles = {}
    post = []
    names = {}
    for year in ARCHIVES:
        path = get(year, URL + year + "_rr1.zip", 90 * MB)
        history, rows = sample(path, year)
        stats = comparison(rows, int(year) - 1)
        archives[year] = {"selection": history, **stats}
        planned = request_cases(rows)
        other = additional(rows)
        require(len(planned) == 9 and not planned.keys() & other.keys(), "review design changed")
        subset = {**planned, **other}
        post.extend(year + "_" + k for k in other)
        roles.update({year + "_" + k: v for k, v in subset.items()})
        names.update(labels(path, {(r.sub.acc, r.series, r.cl) for r, h in subset.values()}))
    require(len(post) <= 10 and len(roles) <= 28, "review limit exceeded")
    filings, paths = case_inputs(roles, get)
    require(used == meta.keys(), "unregistered source")
    checks = inspect(paths, roles, names)
    return {
        "spec_digests": spec,
        "sources": meta,
        "checks": {
            "archives_by_filing_year": archives,
            "filings": filings,
            "post_aggregate_diagnostic_roles": sorted(post),
            "cases": checks,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Fetch missing frozen SEC inputs")
    args = parser.parse_args()
    saved = json.loads(RESULTS.read_bytes())
    require(saved["spec_digests"] == protocols(), "changed protocol")
    require(audit(saved["sources"], args.fetch) == saved, "different prospectus results")
    print("Verified both RR cohorts, horizon statistics and 28 targeted review roles.")


if __name__ == "__main__":
    main()
