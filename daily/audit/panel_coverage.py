"""How much of a price panel is present? No security selection, signals or returns."""

import argparse
import json
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal as D
from statistics import median

from . import filings, holdings, valuation
from . import panel_inputs as p
from .sources import NPORT, digest, require


def summary(identified, prices, days, early, recent):
    """Count even partial coverage on a fixed denominator."""
    end = days[-1]
    obs = set(days)
    fields = Counter()
    n = []
    for symbol in identified:
        history = prices.get(symbol, set())
        stamps = obs & history
        endpoints = early in history and recent in history
        enough = len(stamps) >= p.MINIMUM
        n.append(len(stamps))
        fields["any_price"] += bool(stamps)
        fields["final_price"] += end in history
        fields["early_price"] += early in history
        fields["recent_price"] += recent in history
        fields["both_older_endpoints"] += endpoints
        fields["at_least_55"] += enough
        fields["all_60"] += len(stamps) == p.N
        fields["at_least_55_with_final_and_both_endpoints"] += (
            enough and end in history and endpoints
        )
    return {
        "keys": len(n),
        "median_price_days": median(n) if n else None,
        "max_price_days": max(n, default=None),
        **fields,
    }


def symbol_coverage(panel, dupes, record, days, early, recent):
    dates, priced, ids, names, repeats = record
    reasons = Counter()
    strict = set()
    for symbol in panel:
        observed = ids.get(symbol, set())
        if symbol in dupes:
            reasons["repeated_stock_row"] += 1
        elif symbol in repeats:
            reasons["multiple_cns_rows"] += 1
        elif not observed:
            reasons["no_cns_key"] += 1
        elif len(observed) > 1:
            reasons["several_keys"] += 1
        elif not valuation.valid_key(next(iter(observed))):
            reasons["invalid_key"] += 1
        elif names[next(iter(observed))] != {symbol}:
            reasons["multiple_names"] += 1
        else:
            strict.add(symbol)
    require(sum(reasons.values()) + len(strict) == len(panel), "accounting for symbols")
    common = {s: priced.get(s, set()) & active for s, active in panel.items()}
    loose = summary(panel, priced, days, early, recent)
    filtered = {}
    for result, scope in [(loose, panel), (filtered, strict)]:
        n = [len(common[s]) for s in scope]
        joint = [s for s in scope if len(common[s]) >= p.MINIMUM]
        result.update(
            {
                "median_joint_days": median(n) if n else None,
                "max_joint_days": max(n, default=None),
                "at_least_55_joint": len(joint),
                "all_60_joint": n.count(p.N),
                "at_least_55_joint_with_final_and_both_endpoints": sum(
                    days[-1] in priced[s] and early in priced[s] and recent in priced[s]
                    for s in joint
                ),
            }
        )
    return {
        "sessions_with_any_settlement_label": len(set(days) & dates),
        "final_has_label": days[-1] in dates,
        "early_has_label": early in dates,
        "recent_has_label": recent in dates,
        "loose": loose,
        "strict_exclusions_in_order": dict(reasons),
        "strict": {**summary(strict, priced, days, early, recent), **filtered},
    }


def mark_comparison(closing, reported):
    unique = both = near = 0
    for key in reported:
        observations = closing.get(key, [])
        if len(observations) != 1 or observations[0] is None:
            continue
        unique += 1
        if reported[key] is not None:
            both += 1
            near += abs(reported[key] - observations[0]) <= D("0.01")
    return {
        "one_closing_reference": unique,
        "usable_mark_and_reference": both,
        "within_one_cent": near,
    }


def fund_coverage(items, paths, days, early, recent):
    require(str(days[-1]) == p.FIRST, "historical observation mismatch")
    price_days = defaultdict(set)
    closing = defaultdict(list)
    for t, key, _, px in items:
        if px is not None:
            price_days[key].add(t)
        if t == days[-1]:
            closing[key].append(px)
    funds = {}
    for name in p.FUNDS:
        cik, series, _, acc = NPORT[name]
        key = f"nport_{name}_{p.FIRST}"
        accepted = filings.accepted(paths[key + "_index"], acc)
        rows = holdings.extract(paths[key], cik, series, p.FIRST)
        groups = defaultdict(list)
        for row in rows:
            identifier = row.findtext("{*}cusip")
            if valuation.valid_key(identifier):
                groups[identifier].append(row)
        values = {k: holdings.price(v[0]) for k, v in groups.items() if len(v) == 1}
        counts = summary(values, price_days, days, early, recent)
        funds[name] = {
            "accepted_lag_days": (accepted.date() - date.fromisoformat(p.FIRST)).days,
            "common_long_rows": len(rows),
            "invalid_or_absent_rows": len(rows) - sum(map(len, groups.values())),
            "duplicate_key_rows": sum(len(v) for v in groups.values() if len(v) > 1),
            "unique_key_coverage": counts,
            "mark_consistency": mark_comparison(closing, values),
        }
    return funds


def audit(fetch=False):
    pinned, calendar, paths, archives, mid = p.files(fetch)
    frames = {}
    holdings_report = None
    for q in p.QUARTERS:
        days, early, recent = p.window(calendar, q)
        panel, dupes, stats = p.activity(mid[q], q, days)
        require(panel, "empty activity panel")
        obs = p.records(p.relevant(archives, calendar, {*days, early}), panel)
        frames[str(days[-1])] = {
            "early_endpoint": str(early),
            "recent_endpoint": str(recent),
            "first_session": str(days[0]),
            "activity": stats,
            **symbol_coverage(panel, dupes, obs, days, early, recent),
        }
        if q == p.QUARTERS[0]:
            data = p.relevant(archives, calendar, {*days, early})
            holdings_report = fund_coverage(data, paths, days, early, recent)
    return {
        "plan_sha256": digest(p.PLAN),
        **pinned,
        "scope": "Only availability by historical field, with an intentionally permissive ticker match and a stricter identifier consistency check. A missing failure balance is not a missing trade. Settlement reports are delayed and the dates are approximate. No index membership, rankings, trading, returns or quotes.",
        "quarter_ends": frames,
        "fund_anchors": holdings_report,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="Fetch missing previously registered files"
    )
    saved = json.loads(p.REPORT.read_bytes())
    require(audit(parser.parse_args().fetch) == saved, "panel coverage changed")
    print("Verified price availability for six snapshots and three historical holding files.")


if __name__ == "__main__":
    main()
