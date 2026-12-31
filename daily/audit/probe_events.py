"""Named controls for normalizing a source into event types, units and filing vintages."""

import json
import re
from decimal import Decimal

from .markets import distributions
from .sources import require

REVIEW = "SPY_2006_06"
NUMERIC = re.compile(r"\d{1,15}(?:\.\d{1,12})?")


def controls(main, sector, workbook):
    """Facts per eligible predecessor share, no assertion about broker delivery."""
    split = main["apple_split"]
    x = sector["in_kind"]
    close = sector["events"]["XLFS_exit"]
    exit = main["exit_terms"]
    one = exit["rights_for_eligible_old_shares"]["1"]
    gci = one["legacy_gci"]
    cel = one["celgene"]
    (issue,) = main["history"]["spy"]["payment_dates_to_investigate"]
    require(issue["ex"] == "2006-06-16" and issue["status"] == "quarantined", "check payment issue")

    def clock(event):
        row = exit["filing_clock"][event]
        return {"effective": row["effective"], "accepted_et": row["accepted_et"]}

    expected = {
        REVIEW: {"ex_date": issue["ex"], "payment_status": "QUARANTINED"},
        "AAPL_2020": {
            "kind": "SPLIT",
            "first_post": split["first_split_adjusted_session"],
            "new_per_old": str(split["shares_after_per_before"]),
        },
        "XLF_2016": {
            "kind": "IN_KIND",
            "receive": "XLRE",
            "units_per_old": x["XLRE_per_XLF"],
            "ex_date": x["ex_in_workbook"],
            "record": x["record"],
            "pay": x["paid_by_fund"],
        },
        "XLFS_2016": {
            "kind": "LIQUIDATION",
            "announced_last": close["announced_last_trading_day"],
            "halt_before_open": close["halt_before_open"],
            "exchange_filed": close["exchange_filing"],
        },
        "GCI_2019": {
            "kind": "CASH_STOCK",
            **clock("legacy_gci"),
            "legacy_cik": "1635718",
            "successor_cik": "1579684",
            "prior_symbol": "NEWM",
            "successor_symbol": "GCI",
            "fixed_cents": str(gci["fixed_cents"]),
            "units_per_old": str(Decimal(gci["fraction_in_ten_thousandths"]) / 10000),
            "fraction_rule": "CASH_IN_LIEU",
        },
        "LNKD_2016": {
            "kind": "CASH",
            **clock("linkedin"),
            "fixed_cents": str(one["linkedin_fixed_cents"]),
        },
        "CELG_2019": {
            "kind": "CASH_STOCK_CVR",
            **clock("celgene"),
            "receive": "BMY",
            "units_per_old": str(cel["bmy_shares"]),
            "fixed_cents": str(cel["fixed_cents"]),
            "rights_per_old": str(cel["cvr"]),
            "conditional_cents": str(cel["contingent_only_if_all_milestones_cents"]),
        },
        "BMY_CVR_2021": {
            "kind": "TERMINATION",
            **clock("cvr_termination"),
            "milestone_payment_cents": "0",
        },
        "OLD_COPPER_2021": {
            "kind": "CANCELLATION",
            **clock("penney"),
            "fixed_cents": str(one["penney_fixed_cents"]),
        },
        "HERTZ_2021": {
            "kind": "CASH_STOCK_ELECTION",
            **clock("hertz"),
            "fixed_cents": str(one["hertz_fixed_cents"]),
        },
    }
    for i, (ex, (pay, cash)) in enumerate(sorted(distributions(workbook).items()), 1):
        expected[f"SPY_2019_{i}"] = {
            "kind": "CASH_DISTRIBUTION",
            "ex_date": str(ex),
            "pay": str(pay),
            "usd_per_share": str(cash),
        }
    for report in main["microsoft_fy2016"]:
        expected["MSFT_FY2016_" + report["accession"]] = {
            "accepted_et": report["accepted_et"],
            "net_income_usd": str(report["net_income_usd"]),
        }
    return expected


def unique(pairs):
    require(len(pairs) == len(dict(pairs)), "duplicate object key")
    return dict(pairs)


def parse(text):
    require(len(text) <= 100_000, "expected a small case file only")
    obj = json.loads(text, object_pairs_hook=unique)
    require(isinstance(obj, dict), "expected an object keyed by sample case")
    return obj


def matches(k, got, want):
    if k in {"units_per_old", "usd_per_share"}:
        return bool(NUMERIC.fullmatch(got) and Decimal(got) == Decimal(want))
    return got == want


def compare(expected, records):
    """Do not echo any adapter values, identifiers or unexpected field names."""
    require(records.keys() <= expected.keys(), "unknown case")
    tally = {"matches": 0, "missing": 0, "different": 0, "complete": 0}
    details = {}
    for name, want in expected.items():
        fields = records.get(name, {})
        require(
            isinstance(fields, dict) and fields.keys() <= want.keys(), f"unknown fields in {name}"
        )
        row = {}
        for key, value in want.items():
            got = fields.get(key)
            require(
                got is None or isinstance(got, str), f"expected a string or null at {name}.{key}"
            )
            if got is None or not got.strip():
                state = "missing"
            else:
                state = "matches" if matches(key, got, value) else "different"
            tally[state] += 1
            row[key] = state
        complete = all(v == "matches" for v in row.values())
        tally["complete"] += complete
        details[name] = {
            "fields": row,
            "all_fields_match": complete,
            "manual_payment_review": name == REVIEW,
        }
    return {
        "cases": details,
        "counts": tally,
        "all_sample_fields_match": tally["complete"] == len(expected) > 0,
        "approval": False,
    }


def exercises(expected):
    """Compare with a deliberately broken, explicitly synthetic adapter."""
    broken = {k: v.copy() for k, v in expected.items()}
    broken["XLF_2016"]["kind"] = "CASH_DISTRIBUTION"
    del broken["XLF_2016"]["receive"]
    broken["GCI_2019"]["successor_cik"] = broken["GCI_2019"]["legacy_cik"]
    broken["CELG_2019"]["fixed_cents"] = "5900"
    broken["CELG_2019"]["conditional_cents"] = "0"
    broken["AAPL_2020"]["new_per_old"] = "1"
    broken["SPY_2019_1"]["pay"] = broken["SPY_2019_1"]["ex_date"]
    broken[REVIEW]["payment_status"] = "ASSUMED"
    ms = sorted(k for k in expected if k.startswith("MSFT_"))
    for name in ms[:-1]:
        broken[name]["net_income_usd"] = broken[ms[-1]]["net_income_usd"]
    incomplete = {k: v for k, v in expected.items() if k.startswith("SPY_2019")}
    return {
        "all_supplied": compare(expected, expected),
        "four_distributions_only": compare(expected, incomplete)["counts"],
        "wrong_adapter": compare(expected, broken)["counts"],
    }
