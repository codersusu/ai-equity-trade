"""Compute the public data QA report. No network activity unless --fetch is given."""

import argparse
import json
import sys
from pathlib import Path

from . import (
    affordability,
    auction_access,
    benchmark_reports,
    bills,
    cadence,
    calendar_nav,
    calendars,
    costs,
    currency,
    disclosures,
    europe,
    exit_terms,
    factor_audit,
    filings,
    fund_accounts,
    fund_benchmarks,
    fund_units,
    history,
    holdings,
    identity,
    international,
    japan,
    markets,
    momentum_holdings,
    nav_boundary,
    nav_check,
    overseas,
    profit_review,
    purchase_tax,
    settlement,
    stress,
    trend_fund,
    valuation,
    vintage_prices,
)
from .sources import CACHE, REFERENCE, URLS, fetch, inputs, require, save_json


def get_index(cache: Path, refresh=False):
    # Resume a partial run without downloading the large SEC file twice.
    pending = cache / "pending.json"
    if pending.exists() and not refresh:
        index = json.loads(pending.read_bytes())
    else:
        index = {}
    for key in URLS:
        if key not in index:
            print(f"Downloading {key}", file=sys.stderr, flush=True)
            index[key] = fetch(key, cache)
            save_json(pending, index)
    return index


def evaluate(index):
    files = inputs(index, CACHE)
    nav_result = nav_check.audit(files)
    timing = calendars.audit(files)
    jpx = japan.audit(files)
    require(timing["tokyo_sessions_2019"] == jpx["sessions_in_2019"], "JPX session counts differ")
    return {
        "schema": 1,
        "sources": index,
        "checks": {
            **filings.audit(files),
            "microsoft_disclosure_chain": disclosures.audit(files),
            **markets.audit(files),
            "fund_disclosures": holdings.audit(files),
            "spy_annual_accounting": fund_accounts.audit(files),
            "published_benchmarks": benchmark_reports.audit(files),
            "spy_prospectus_reinvestment": calendar_nav.audit(files),
            "paired_nav_unit_checks": fund_units.audit(files),
            "momentum_fund_directory": fund_benchmarks.audit(files),
            "momentum_fund_holdings": momentum_holdings.audit(files),
            "large_cap_trend_fund": trend_fund.audit(files),
            "tse_dec_2019": jpx,
            "market_clocks": timing,
            "overseas_review_clock": overseas.audit(files),
            "review_clock": cadence.audit(files),
            "spy_opening_order_sizes": auction_access.audit(files),
            "history": history.audit(files),
            "archived_prices": vintage_prices.audit(files),
            "stress_sessions": stress.audit(files),
            "spy_nav_reconciliation": nav_result,
            "spy_nav_boundary_challenge": nav_boundary.audit(files, nav_result),
            "published_momentum": factor_audit.audit(files),
            "settlement_labels": settlement.audit(files),
            "treasury_bill_auctions": bills.audit(files),
            "security_keys_2019q4": identity.audit(files),
            "exit_terms": exit_terms.audit(files),
            "quarter_end_valuations": valuation.audit(files),
            "country_funds": international.audit(files),
            "european_registers": europe.audit(files),
            "gross_profit_data": profit_review.audit(files),
            "currency_valuation": currency.audit(files),
            "transaction_taxes": purchase_tax.audit(files),
            "spy_unit_checks_2019_2020": affordability.audit(files),
        },
        "illustrative_costs": costs.audit(),
    }


def compare(current, ref):
    """Distinguish numerical drift from harmless file refreshes. Neither is silently ignored."""
    different = [
        k
        for k in sorted(set(ref["sources"]) | set(current["sources"]))
        if current["sources"].get(k, {}).get("sha256") != ref["sources"].get(k, {}).get("sha256")
    ]
    changed = [
        key
        for key in ("schema", "checks", "illustrative_costs")
        if current.get(key) != ref.get(key)
    ]
    return different, changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--fetch", action="store_true", help="get fresh public inputs, resume on retry"
    )
    mode.add_argument(
        "--frozen", action="store_true", help="use published hashes in local object store"
    )
    mode.add_argument("--costs", action="store_true", help="print the hypothetical fee table only")
    parser.add_argument("--restart", action="store_true", help="ignore an incomplete --fetch")
    parser.add_argument("--strict", action="store_true", help="fail also on any source hash change")
    args = parser.parse_args()
    if args.restart and not args.fetch:
        parser.error("--restart requires --fetch")
    if args.costs:
        print(json.dumps(costs.audit(), indent=2))
        return 0
    ref = json.loads(REFERENCE.read_bytes()) if REFERENCE.exists() else None
    if args.fetch:
        index = get_index(CACHE, args.restart)
    elif args.frozen:
        require(ref is not None, "reference is missing")
        index = ref["sources"]
    else:
        latest = CACHE / "index.json"
        require(latest.is_file(), "no cached snapshot. Run python -m audit --fetch first")
        index = json.loads(latest.read_bytes())
    report = evaluate(index)
    save_json(CACHE / "round1.json", report)
    if args.fetch:
        save_json(CACHE / "index.json", index)
        (CACHE / "pending.json").unlink(missing_ok=True)
    print(f"{len(index)} inputs verified. Report written to .cache/round1.json")
    if ref is None:
        print("No published reference to compare.")
        return 1
    different, changed = compare(report, ref)
    if different:
        print("Changed source hashes:", ", ".join(different))
    if changed:
        print("Re-evaluate before updating the reference. Changed sections:", ", ".join(changed))
        return 1
    print("All checks and fee calculations match the reference.")
    return int(bool(different) and (args.strict or args.frozen))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError) as error:
        sys.exit(f"Audit stopped. {error}")
