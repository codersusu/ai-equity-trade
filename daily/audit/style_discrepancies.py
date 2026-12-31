"""Follow-up to the posted style discrepancies. Never select by apparent performance."""

import argparse
import json
from decimal import Decimal as D

from . import factor_audit as mom
from . import published_styles as styles
from . import style_arithmetic as ar
from . import style_formats as fmt
from . import styles_inputs as src
from .sources import digest, require


def direction(a):
    return int(a > 0) - int(a < 0)


def discrepancy(left, right, raw, tolerance):
    require(
        left.keys() == right.keys() and list(left) == sorted(left) and tolerance >= 0,
        "incompatible months",
    )
    delta = {t: right[t] - left[t] for t in left}
    affected = [t for t, z in delta.items() if abs(z) > tolerance]
    worst = max(delta, key=lambda t: abs(delta[t]))
    return {
        "n": len(left),
        "outside": affected,
        "max_abs_bp": mom.rounded(abs(delta[worst])),
        "mean_change_bp": mom.rounded(mom.mean(list(delta.values()))),
        "sign_changes_outside": sum(direction(left[t]) != direction(right[t]) for t in affected),
        "strict_reversals_outside": sum(left[t] * right[t] < 0 for t in affected),
        "worst": {
            "month": worst,
            "before_bp": mom.rounded(left[worst]),
            "after_bp": mom.rounded(right[worst]),
            "source_bp": [mom.rounded(z) for z in raw[worst]],
        }
        if affected
        else None,
    }


def issues(block):
    a = block["market"][1]
    b = block["ff5"][1]
    require(list(b) == list(a) == mom.months(), "wrong release period")
    raw = {t: (a[t][0], a[t][3], b[t][0], b[t][5]) for t in a}
    m3 = {t: q[0] + q[3] for t, q in a.items()}
    m5 = {t: q[0] + q[5] for t, q in b.items()}
    return {
        "database": block["ff5"][0],
        "market_ff5_minus_ff3": discrepancy(m3, m5, raw, D(0)),
        "rf_ff5_minus_ff3": ar.gaps([b[t][5] - a[t][3] for t in a]),
        "hml_ff5_minus_ff3": ar.gaps([b[t][2] - a[t][2] for t in a]),
    }


def market_sensitivity(block):
    def stats(r):
        out = {}
        for k in ar.STYLES:
            a = r["summary"][k]
            out[k] = {
                "mean_minus_market_bp": a["views"]["large_minus_market"]["monthly_mean_bp"],
                "lags_when_posted_positive": a["large_trails_market_despite_positive_posted"],
            }
            if k != "momentum":
                d = r["with_momentum"][k]
                out[k]["relative_correlation"] = d["correlations"]["large_minus_market"]
                out[k]["momentum_lags"] = d["momentum_below_market"]["months"]
                out[k]["negative_market_months"] = d["negative_market"]["months"]
                out[k]["both_large_negative"] = d["negative_market"]["both_large_negative"]
        return out

    # In a copy, replace only market and RF in the common market reference.
    new = {
        t: (q[0], block["market"][1][t][1], block["market"][1][t][2], q[5])
        for t, q in block["ff5"][1].items()
    }
    modified = {**block, "market": (block["ff5"][0], new)}
    return {
        "original_ff3": stats(styles.region(block)),
        "alternative_ff5": stats(styles.region(modified)),
    }


def cell_sensitivity(block, k):
    require(k in ("profit", "invest"), "review only the affected series")
    raw = block[k][1]
    posted = {t: q[3 if k == "profit" else 4] for t, q in block["ff5"][1].items()}
    # Independently, average small and big first. CMA reverses the sort.
    computed = {
        t: ((sl + bl) / 2 - (sh + bh) / 2) * (1 if k == "invest" else -1)
        for t, (sl, _, sh, bl, _, bh) in raw.items()
    }
    paired = [r[0] for r in block["mom"][1].values()]
    result = discrepancy(computed, posted, raw, ar.TOLERANCE)
    for name, q in (("cell_based", computed), ("published", posted)):
        vals = list(q.values())
        result[name] = {
            "mean_bp": mom.rounded(mom.mean(vals)),
            "correlation_with_posted_momentum": ar.corr(vals, paired),
        }
    return result


def audit(meta, fetch=False):
    data, shared, compared, pairs = fmt.inputs(meta, fetch)
    old = json.loads(src.REPORT.read_bytes())["regions"]
    require(
        {k: styles.region(d) for k, d in data.items()} == old, "replay first report before review"
    )
    return {
        "spec_sha256": digest(fmt.PLAN),
        "original_report_sha256": digest(src.REPORT),
        "sources": meta,
        "primary_sha256": shared,
        "check_formats": compared,
        "us_same_release_comparisons": {
            name: issues(v) for name, v in {**pairs, "current": data["US"]}.items()
        },
        "us_alternate_market": market_sensitivity(data["US"]),
        "international_posted_minus_cells": {
            f"{r}_{k}": cell_sensitivity(data[r], k)
            for _, r, k, _ in fmt.twins()
            if k in ("profit", "invest")
        },
        "scope": "Diagnostic after seeing the differences. US worst source fields in bp: three-factor excess and RF, five-factor excess and RF. International worst rows: small low, middle, high, then big low, middle, high. No cause attributed. The same provider's format is not an independent source.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Fetch missing fixed archives only")
    ref = json.loads(fmt.RESULT.read_bytes())
    require(audit(ref["sources"], parser.parse_args().fetch) == ref, "vintage check differs")
    print("Verified 9 TXT twins and 4 pairs of dated archives, stopping at December 2011.")


if __name__ == "__main__":
    main()
