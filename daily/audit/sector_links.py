"""Two declared security-identity tests. No issuer or price lookups on name alone."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from decimal import Decimal as D
from fractions import Fraction as F
from statistics import median

from . import valuation as v
from .sources import require


def valid_isin(code):
    """ISO 6166 length and alphabet, with the modulus-10 double-add-double check."""
    if not code or not re.fullmatch(r"[A-Z]{2}[0-9A-Z]{9}[0-9]", code):
        return False
    digits = "".join(str(int(c, 36)) for c in code)
    total = 0
    for i, c in enumerate(reversed(digits)):
        a = int(c) * (1 + i % 2)
        total += a // 10 + a % 10
    return total % 10 == 0


def reconcile(values, net):
    require(
        net > 0 and values and all(v.value > 0 and v.units > 0 for v in values), "invalid sleeve"
    )
    errors = [abs(v.value / net * 100 - v.pct) for v in values]
    return {
        "ec_long_count": len(values),
        "pct_of_net_by_value": f"{sum(x.value for x in values) / net * 100:.6f}",
        "max_percentage_error_pp": f"{max(errors):.9f}",
        "above_005_pp": sum(e > D("0.005") for e in errors),
        "valid_local": sum(x.local is not None for x in values),
        "valid_isin": sum(valid_isin(x.isin) for x in values),
    }


def assign(rows, use_isin):
    selected = {}
    invalid = 0
    collisions = Counter()
    for x in rows:
        key = x.isin if use_isin else x.local
        if not (valid_isin(key) if use_isin else v.valid_key(key)):
            invalid += 1
            continue
        collisions[key] += 1
        selected[key] = x
    repeated = {k for k, n in collisions.items() if n > 1}
    unique = {k: x for k, x in selected.items() if k not in repeated}
    stats = {
        "total": len(rows),
        "invalid": invalid,
        "repeated_ids": len(repeated),
        "rows_on_repeated_ids": sum(collisions[k] for k in repeated),
        "unique": len(unique),
    }
    require(
        stats["total"] == invalid + stats["unique"] + stats["rows_on_repeated_ids"],
        "incomplete key check",
    )
    return unique, stats


def match(books, spy, use_isin):
    all_sector = [x for b in books.values() for x in b]
    a, left = assign(all_sector, use_isin)
    b, right = assign(spy, use_isin)
    both = set(a) & set(b)
    unequal = sum(a[k].value * b[k].units != b[k].value * a[k].units for k in both)
    local_conflicts = sum(
        a[k].local != b[k].local and bool(a[k].local and b[k].local) for k in both
    )
    by_local = defaultdict(set)
    for x in [*all_sector, *spy]:
        if x.local and valid_isin(x.isin):
            by_local[x.local].add(x.isin)
    issues = sum(len(x) > 1 for x in by_local.values())
    ok = len(both) == left["total"] == right["total"] and not local_conflicts and not issues
    return {
        "funds": left,
        "spy": right,
        "paired": len(both),
        "funds_only": len(a) - len(both),
        "spy_only": len(b) - len(both),
        "pair_different_marks": unequal,
        "conflicts_with_valid_local": local_conflicts,
        "local_referring_to_multiple_isins": issues,
        "complete_partition": bool(ok),
    }


def modal_key(rows):
    by_key = defaultdict(set)
    for x in rows:
        if x.local:
            by_key[x.local].add(x.report)
    sizes = Counter({k: len(v) for k, v in by_key.items()})
    n = len({x.report for x in rows})
    leaders = [k for k, c in sizes.items() if c == max(sizes.values())]
    key = leaders[0] if len(leaders) == 1 and 3 * sizes[leaders[0]] >= 2 * n else None
    return key, {
        "candidate_series": n,
        "valid_keys": len(sizes),
        "largest_support": max(sizes.values(), default=0),
        "unusable_key_rows": sum(x.local is None for x in rows),
    }


def compare_marks(rows, key, managers):
    px = [F(x.value) / F(x.units) for x in rows]
    center = median(px) if px else None
    registrants = len({x.cik for x in rows})
    institutions = [m[key] for m in managers if key in m] if key else []
    t = F(1, 100)
    within = near = 0
    for records in institutions:
        if center is None:
            continue
        units = sum(q for q, _ in records)
        total = sum(v for _, v in records)
        residual = abs(center * units - total)
        allowed = len(records) * 500
        within += int(residual <= allowed)
        near += int(residual <= allowed + t * units)
    ok = registrants >= 3 and near > 0
    return (center if ok else None), {
        "series": len(px),
        "registrants": registrants,
        "distinct_marks": len(set(px)),
        "within_a_cent": sum(abs(x - center) <= t for x in px),
        "beyond_a_cent": sum(abs(x - center) > t for x in px),
        "available_13f": len(institutions),
        "inside_13f": within,
        "inside_13f_plus_cent": near,
        "accepted": ok,
    }


def fund_marks(tickers, rows, mapping, managers):
    """Never use confirmed alternative keys to improve the original ticker-lookup result."""
    multi = Counter((x.report, x.local) for x in rows if x.local)
    first, info = {}, {}
    for t in tickers:
        group = [x for x in rows if t in x.symbols]
        k, meta = modal_key(group)
        first[t] = k
        info[t] = meta
    collisions = Counter(first.values())
    cross = {t: k for k, t in mapping.items()}
    diag = {}
    marks = {"ticker": {}, "filing": {}}
    for t in sorted(tickers):
        diag[t] = {}
        same = [x for x in rows if t in x.symbols and x.local]
        conflict = any(x.local != cross.get(t) for x in same)
        diag[t]["different_ticker_and_filing_keys"] = conflict
        for source, accepted in marks.items():
            if source == "ticker":
                k = first[t]
                group = [x for x in rows if t in x.symbols]
                key_pass = k is not None and collisions[k] == 1
                extras = info[t] | {"symbol_key_reused": k is not None and collisions[k] > 1}
            else:
                k = cross.get(t)
                group = [x for x in rows if k and x.local == k]
                key_pass = k is not None and not conflict
                extras = {}
            tally = Counter()
            keep = []
            for x in group:
                if not key_pass or x.local != k:
                    tally["key"] += 1
                elif x.symbols and x.symbols != {t}:
                    tally["conflicting_ticker"] += 1
                elif multi[x.report, k] > 1:
                    tally["repeated_in_report"] += 1
                else:
                    keep.append(x)
            require(len(keep) + sum(tally.values()) == len(group), "candidate reconciliation")
            require(len(keep) == len({x.report for x in keep}), "duplicate series mark")
            p, stats = compare_marks(keep, k, managers)
            diag[t][source] = extras | {"candidates": len(group), "excluded": dict(tally)} | stats
            if p is not None:
                accepted[t] = p
    return diag, marks
