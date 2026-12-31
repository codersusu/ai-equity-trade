"""Join a small set of shares to SEC N-PORT holdings, including missingness counts."""

from collections import Counter, defaultdict
from decimal import Decimal as D
from zipfile import ZipFile

from .mark_inputs import (
    DATES,
    EWC_ACC,
    EWC_CIK,
    EWC_SERIES,
    Mark,
    cusip,
    extract,
    group_reports,
    unique_reports,
)
from .mark_statistics import combine
from .sources import require


def candidate_ids(z, assets):
    matches = set()
    table = extract(z, "IDENTIFIERS")
    keys = next(table)
    i, j = map(keys.index, ("HOLDING_ID", "IDENTIFIER_ISIN"))
    selected = {k.encode("ascii") for k in assets}
    n = 0
    for row in table:
        n += 1
        if row[j] in selected:
            matches.add(row[i])
    return matches, n


def raw_candidates(z, ids, keys):
    """Match only by stable fields; neither names nor current trading symbols are used."""
    table = extract(z, "FUND_REPORTED_HOLDING")
    names = next(table)
    ih, ic = map(names.index, ("HOLDING_ID", "ISSUER_CUSIP"))
    cusips = {k.encode("ascii") for k in keys}
    n = 0
    rows = {}
    count = Counter()
    for rec in table:
        n += 1
        h = rec[ih]
        if h in ids or rec[ic] in cusips:
            require(h.isdigit() and h not in rows, "ambiguous holding key")
            rows[h] = {k: v.decode("utf-8") for k, v in zip(names, rec, strict=True)}
            count["id_match"] += int(h in ids)
            count["secondary_match"] += int(rec[ic] in cusips)
    require(ids <= rows.keys(), "orphan ISIN")
    return rows, n, dict(count)


def all_keys(z, ids):
    """Do not assume one reported identifier per holding."""
    keys = defaultdict(set)
    table = extract(z, "IDENTIFIERS")
    names = next(table)
    i, j = map(names.index, ("HOLDING_ID", "IDENTIFIER_ISIN"))
    for rec in table:
        if rec[i] in ids and rec[j] not in {b"", b"N/A"}:
            keys[rec[i]].add(rec[j].decode("ascii"))
    return keys


def eligible(row, canada):
    tests = [
        (row["CURRENCY_CODE"] in (("CAD", "USD") if canada else ("USD",)), "currency"),
        (row["PAYOFF_PROFILE"] == "Long", "side"),
        (row["UNIT"] == "NS", "units"),
        (row["IS_RESTRICTED_SECURITY"] == "N", "restriction"),
        (row["FAIR_VALUE_LEVEL"] == "1", "fair_value"),
        (not row["DERIVATIVE_CAT"], "derivative"),
        (not canada or row["ASSET_CAT"] == "EC", "asset"),
        (not canada or row["ISSUER_TYPE"] == "CORP", "issuer"),
    ]
    for good, why in tests:
        if not good:
            return why, None
    if not row["BALANCE"] or not row["CURRENCY_VALUE"]:
        return "missing_value", None
    units, value = D(row["BALANCE"]), D(row["CURRENCY_VALUE"])
    if units <= 0 or value <= 0:
        return "nonpositive", None
    fx = D(row["EXCHANGE_RATE"]) if row["CURRENCY_CODE"] == "CAD" and row["EXCHANGE_RATE"] else None
    return "used", Mark(units, value, fx)


def canadian_identity(keys, cs, bases, secondary):
    if len(keys) > 1:
        return "multiple_isins", None
    primary = next(iter(keys), None)
    if primary not in bases:
        return ("secondary_only" if not primary else "secondary_other_isin"), None
    expected = bases[primary].cusip
    if cs and ((expected and expected != cs) or (cs in secondary and secondary[cs] != primary)):
        return "conflicting_identifiers", None
    return ("both" if cs and cs == expected else "isin_only"), primary


def select(rows, keys, bases, anchors, filings, allowed):
    secondary = {v.cusip: k for k, v in bases.items() if v.cusip}
    require(not secondary.keys() & anchors.keys(), "asset families overlap")
    ca = defaultdict(list)
    strong = defaultdict(list)
    us = defaultdict(list)
    types = Counter()
    reasons = {"canada": Counter(), "us": Counter()}
    ca_keys = Counter()
    missing_fx = Counter()
    raw_confirmed = set()
    child_counts = Counter()
    weaker = set()
    for h, row in rows.items():
        a = row["ACCESSION_NUMBER"]
        f = filings[a]
        cc = row["CURRENCY_CODE"]
        cs = cusip(row["ISSUER_CUSIP"])
        canada = cs not in anchors
        kind = "canada" if canada else "us"
        r = reasons[kind]
        if (canada and f.date != DATES[0]) or (not canada and f.date not in DATES):
            r["different_date"] += 1
            continue
        if a not in allowed:
            r["ineligible_report"] += 1
            continue
        values = keys.get(h, set())
        if canada:
            identity, asset = canadian_identity(values, cs, bases, secondary)
            ca_keys[identity] += 1
            if asset is None:
                r[identity] += 1
                if identity == "secondary_only":
                    weaker.add(secondary[cs])
                continue
        else:
            require(not (values & bases.keys()), "ambiguous Canadian and US identifiers")
            asset = anchors[cs]
        why, mark = eligible(row, canada)
        if a == EWC_ACC:
            require(
                asset in bases and f.cik == EWC_CIK and f.series == EWC_SERIES, "check EWC identity"
            )
            require(
                mark == bases[asset].mark and cc == "CAD" and asset not in raw_confirmed,
                "quarterly extract and original XML disagree",
            )
            raw_confirmed.add(asset)
        if canada and f.cik == EWC_CIK:
            r["same_registrant"] += 1
            continue
        r[why] += 1
        if mark is None:
            continue
        key = (a, asset, cc)
        if canada:
            ca[key].append(mark)
            if identity == "both":
                strong[key].append(mark)
            if cc == "CAD":
                if mark.rate is None:
                    missing_fx["missing"] += 1
                elif mark.rate < 1:
                    missing_fx["lt_one"] += 1
                else:
                    missing_fx["ge_one"] += 1
        else:
            types[f"{asset}_{row['ASSET_CAT']}_{row['ISSUER_TYPE']}"] += 1
            us[key].append(mark)
    require(raw_confirmed == bases.keys(), "not all EWC anchors checked")
    require(sum(sum(r.values()) for r in reasons.values()) == len(rows), "candidate accounting")
    reconciled = []
    for group, name in zip((ca, strong, us), ("canada", "dual_key", "us"), strict=True):
        child_counts[name] = sum(len(v) - 1 for v in group.values())
        reconciled.append({k: combine(v) for k, v in group.items()})
    return {
        "candidate_row_partition": {k: dict(r) for k, r in reasons.items()},
        "ca_identity_before_holding_screen_including_anchor": dict(ca_keys),
        "ca_secondary_only_issues_before_holding_screen": len(weaker),
        "ca_cad_reported_fx": dict(missing_fx),
        "ewc_xml_equal": len(raw_confirmed),
        "us_included_categories": dict(types),
        "additional_rows_in_same_group": dict(child_counts),
    }, reconciled


def parse(path, bases, us):
    with ZipFile(path) as z:
        filings, periods = group_reports(z)
        allowed, forms = unique_reports(filings)
        ids, id_count = candidate_ids(z, bases)
        secondaries = set(us) | {v.cusip for v in bases.values() if v.cusip}
        rows, n, counters = raw_candidates(z, ids, secondaries)
        keys = all_keys(z, rows)
        stats, groups = select(rows, keys, bases, us, filings, allowed)
    return (
        {
            "total_filings": len(filings),
            "report_date_and_type": periods,
            "form_partition": forms,
            "identifier_rows": id_count,
            "holding_rows": n,
            "candidate_rows": len(rows),
            "candidate_methods": counters,
            "ewc_anchors": len(bases),
            "ewc_with_secondary_key": sum(v.cusip is not None for v in bases.values()),
            **stats,
        },
        groups,
        allowed,
    )
