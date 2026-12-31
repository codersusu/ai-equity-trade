"""Compare reported research groups, using the development block only."""

import argparse
import json

from . import factor_audit as mom
from . import style_arithmetic as ar
from . import styles_inputs as src
from .sources import digest, require


def region(block):
    dates = mom.months()
    require(all(list(t[1]) == dates for t in block.values()), "misaligned library tables")
    series = {k: [] for k in ar.STYLES}
    market = []
    differences = {"market_including_rf": [], "rf": [], "hml": []}
    for t in dates:
        excess, _, hml, rf = block["market"][1][t]
        reference = excess + rf
        ff5 = block["ff5"][1][t]
        market.append(reference)
        differences["market_including_rf"].append(ff5[0] + ff5[5] - reference)
        differences["rf"].append(ff5[5] - rf)
        differences["hml"].append(ff5[2] - hml)
        rows = [block["cells"][1][t], *(block[k][1][t] for k in src.FIELDS)]
        factors = [block["mom"][1][t][0], *ff5[2:5]]
        for k, r, p in zip(ar.STYLES, rows, factors, strict=True):
            series[k].append(ar.views(r, p, reference, k))
    return {
        "provider_stamps": {k: tab[0] for k, tab in block.items()},
        "ff5_vs_ff3": {k: ar.gaps(v) for k, v in differences.items()},
        "summary": {k: ar.describe(v) for k, v in series.items()},
        "with_momentum": {
            k: ar.co_movement(series["momentum"], series[k], market) for k in src.FIELDS
        },
    }


def audit(meta, fetch=False):
    data, shared = src.load(meta, fetch)
    return {
        "spec_sha256": digest(src.PLAN),
        "sources": meta,
        "primary_sha256": shared,
        "months": 144,
        "start": mom.FIRST,
        "end": mom.LAST,
        "scope": "Reported value-weighted research cells. Monthly arithmetic in bp. Gross, not tradable. Conditions refer to realized same-month outcomes. No signals, trading simulation, portfolio construction or out-of-sample inference.",
        "regions": {k: region(d) for k, d in data.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Fetch missing fixed archives only")
    ref = json.loads(src.REPORT.read_bytes())
    require(
        audit(ref["sources"], parser.parse_args().fetch) == ref, "published style audit changed"
    )
    print("Verified 28 source archives, four reported groups and four regions, 2000 to 2011 only.")


if __name__ == "__main__":
    main()
