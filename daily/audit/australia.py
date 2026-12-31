"""Australian minimum-parcel and currency timing diagnostics, never historical trading instructions."""

import argparse
import json
from fractions import Fraction as F
from math import ceil
from statistics import median

from . import australia_inputs as inputs
from . import filings, holdings, international
from .basket_budget import show
from .sources import COUNTRY_FUNDS, REFERENCE, digest, require

OPTIONS = ("minimum", "with_brokerage", "protected", "currency_stress")
FLOOR = F(500)
TICKET = F("9.50")
RESERVE = F("1.02") * F("1.0005")
USD = (1000, 10000, 100000)
COUNTS = (1, 10, 30, 50)


def costs(marked):
    require(isinstance(marked, F) and marked >= FLOOR, "new parcel below floor")
    protected = marked * RESERVE + TICKET
    return dict(
        zip(OPTIONS, [marked, marked + TICKET, protected, protected * F("1.01")], strict=True)
    )


def minimum_extra(holding):
    """Minimum marked value to restore the illustrated holding, excluding tickets."""
    require(isinstance(holding, F) and holding >= 0, "wrong preexisting value")
    return max(F(0), FLOOR - holding)


def distribution(arr):
    return {"minimum": min(arr), "median": median(arr), "maximum": max(arr)}


def grid(a, b):
    require(len(a) == len(b) > 0 and min(a + b) > 0, "check paired AUD quotes")
    result = {}
    for capital in USD:
        report = {}
        for name, base in costs(FLOOR).items():
            m = [capital // (base * x) for x in a]
            n = [capital // (base * x) for x in b]
            summary = {"maximum_continuous_slots": distribution(m), "by_target": {}}
            for count in COUNTS:
                threshold = F(capital, count) / base
                diff = sum((i < count) != (j < count) for i, j in zip(m, n, strict=True))
                summary["by_target"][str(count)] = {
                    "threshold_usd_per_aud": threshold,
                    "short_scheduled": sum(x < count for x in m),
                    "short_ex_post": sum(x < count for x in n),
                    "changed_direction": diff,
                }
            report[name] = summary
        result[str(capital)] = report
    return result


def summarize(ordered):
    a = [F(v["scheduled_usd_per_aud"]) for v in ordered]
    b = [F(v["later_history_usd_per_aud"]) for v in ordered]
    r = grid(a, b)
    year = {}
    for key in range(2010, 2022):
        pairs = [
            (x, y) for t, x, y in zip(ordered, a, b, strict=True) if t["sydney"][:4] == str(key)
        ]
        if not pairs:
            continue
        year[str(key)] = {"months": len(pairs)}
        block = grid(*[list(v) for v in zip(*pairs, strict=True)])["10000"]
        for name, items in block.items():
            year[str(key)][name] = items["by_target"]["30"]
    shift = [(y / x - 1) * 10000 for x, y in zip(a, b, strict=True)]
    return show(
        {
            "months": len(ordered),
            "releases_updated_later": [v["issue"] for v in ordered if v["issue"] < v["updated"]],
            "release_not_matched_in_history": [
                v["issue"] for v in ordered if v["scheduled_usd_per_aud"] != v["history_same_date"]
            ],
            "age": {
                field: distribution([v[field] for v in ordered])
                for field in ("quote_age_dates", "release_age_dates", "publication_lag_dates")
            },
            "observed_difference_bp": distribution(shift),
            "absolute_observed_difference_bp": distribution([abs(x) for x in shift]),
            "by_capital": r,
            "annual_10000_30": year,
        }
    )


def parcel(price):
    require(isinstance(price, F) and price > 0, "positive AUD mark needed")
    q = ceil(FLOOR / price)
    require(q >= 1 and (q - 1) * price < FLOOR <= q * price, "quantity rounding failed")
    return q, costs(q * price)["protected"]


def cross_section(files, reference):
    old = json.loads(REFERENCE.read_bytes())["checks"]
    cik, series, acc, country, cc = COUNTRY_FUNDS["EWA"]
    accepted = filings.accepted(files["intl_ewa_index"], acc).isoformat()
    raw = holdings.extract(files["intl_ewa"], cik, series, str(international.PERIOD))
    prior = old["country_funds"]["funds"]["EWA"]
    require(
        prior["accepted_et"] == accepted
        and all(prior[k] == v for k, v in international.coverage(raw, country, cc).items()),
        "EWA sample changed",
    )
    marks = []
    local = F(old["currency_valuation"]["holdings"]["EWA"]["fund_local_per_usd"])
    require(abs(local * reference - 1) < F("0.02"), "currency direction")
    for row in raw:
        if international.assess(row, cc)[1] is None:
            continue
        conversion = F(row.find("{*}currencyConditional").get("exchangeRt"))
        require(conversion == local, "fund FX rate")
        marks.append(conversion * F(row.findtext("{*}valUSD")) / F(row.findtext("{*}balance")))
    require(len(marks) == 62 and reference == F("0.6784"), "changed EWA or H.10 anchor")
    steps, paid = zip(*(parcel(p) for p in marks), strict=True)
    total = costs(FLOOR)["protected"]
    one = [p * reference for p in paid]
    return show(
        {
            "accepted_et": accepted,
            "reported_aud_per_usd": local,
            "reference_usd_per_aud": reference,
            "used": len(marks),
            "whole_units": distribution(steps),
            "overshoot_above_500_aud": distribution(
                [n * p - FLOOR for n, p in zip(steps, marks, strict=True)]
            ),
            "protected_continuous_usd": total * reference,
            "protected_whole_usd": distribution(one),
            "protected_continuous_x30_usd": 30 * total * reference,
            "protected_whole_x30_usd": distribution([30 * p for p in one]),
            "above_one_thirtieth_by_capital": {
                str(c): {
                    "whole": sum(30 * x > c for x in one),
                    "continuous": len(one) * int(30 * total * reference > c),
                }
                for c in USD
            },
            "example_350_minimum_topup_aud": minimum_extra(F(350)),
        }
    )


def audit(extra, fetch=False, refresh=False, expected=None, replay=False):
    spec = json.loads(inputs.PLAN.read_bytes())
    require(
        tuple(spec["slots"]) == COUNTS
        and tuple(spec["budgets_usd"]) == USD
        and {k: F(v) for k, v in spec["conditions"].items()} == costs(FLOOR),
        "budget definition",
    )
    files, hashes, changes, ids, history, data = inputs.materials(
        extra, fetch, refresh, expected, replay
    )
    timeline = inputs.clock_samples(history, data)
    reference = timeline["rows"]["2019-11-29"]
    require(reference["quoted"] == "2019-11-22" and reference["issue"] == "2019-11-25", "EWA week")
    observations = list(timeline["rows"].values())
    subset = [v for v in observations if v["updated_before_review_et_date"]]
    return {
        "spec_sha256": digest(inputs.PLAN),
        "time_spec_sha256": digest(inputs.GUARD),
        "scope": "Current Selfwealth conditions applied to historical reference rates. No account eligibility, original receipt time, execution prices or investment results inferred.",
        "sources": extra,
        "primary_sha256": hashes,
        "normalized_sha256": ids,
        "clocks": timeline,
        "matched_schedule": summarize(observations),
        "earlier_update_only": summarize(subset),
        "ewa_example": cross_section(files, F(reference["scheduled_usd_per_aud"])),
    }, changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    opts = parser.add_mutually_exclusive_group()
    opts.add_argument(
        "--fetch", action="store_true", help="Fetch missing files. Require exact raw digests."
    )
    opts.add_argument(
        "--compare-latest",
        action="store_true",
        help="Request new Fed versions, compare scoped fields and report any raw changes.",
    )
    opts.add_argument(
        "--compare-cached",
        action="store_true",
        help="Recheck the last successful Fed comparison without network access.",
    )
    args = parser.parse_args()
    saved = json.loads(inputs.REPORT.read_bytes())
    evidence, changed = audit(
        saved["sources"],
        args.fetch,
        args.compare_latest,
        saved["normalized_sha256"],
        args.compare_cached,
    )
    require(evidence == saved, "different dates, FX or parcel results")
    if args.compare_latest:
        inputs.save_comparison(changed)
    if changed:
        print(f"Byte-level changes are listed separately in {inputs.COMPARED}.")
    print(
        "Verified AUD budget arithmetic and scoped observations.",
        f"Different raw H.10 files: {len(changed)}. No trade or eligibility inferred.",
    )


if __name__ == "__main__":
    main()
