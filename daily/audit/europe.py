"""Derived counts from ESMA Registers (FIRDS, FITRS, SARIS), cross-checked against SEC N-PORT.

ESMA's public figures are transformed here. These are reference and supervisory
fields, not quotes, a real-time feed, or a list of securities available to a client.
"""

import json
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
from itertools import pairwise
from statistics import median
from sys import intern
from typing import NamedTuple
from zipfile import ZipFile

from lxml import etree

from . import holdings, international
from .sources import COUNTRY_FUNDS, ROOT, digest, require

PLAN = ROOT / "spec" / "europe.json"
ASOF = "2019-11-30"
OTHER = "2019-12-07"
PREV = "2019-11-29"
CANDIDATES = {"EWU": "XLON", "EWQ": "XPAR", "EWG": "XETR"}
# Post hoc diagnostics. Do not silently substitute either for the proposed XETR.
DIAGNOSTICS = {"EWG": ("XETA", "XETU")}
ISO = "{urn:iso:std:iso:20022:tech:xsd:auth."
REF = ISO + "017.001.02}"
TRANS = ISO + "044.001.02}"
# Post hoc check around the 2019 ESMA notices. Delta files must never be treated
# as complete snapshots. No inference about the time at which a file was received.
ANNOUNCEMENTS = {
    "2019-06-21": ("2019-06-15", "2019-06-22"),
    "2019-09-23": ("2019-09-21", "2019-09-28"),
}
SUPPLEMENTARY = (
    "2019-04-06",
    "2019-06-15",
    "2019-06-21",
    "2019-06-22",
    "2019-07-06",
    "2019-09-21",
    "2019-09-23",
    "2019-09-28",
)


class Details(NamedTuple):
    issuer: str
    cfi: str
    admission: str
    termination: str
    notional: str
    reference: str
    published_from: str


def xml_rows(path, base, tag, day, headers):
    """Stream one bounded member. A full reference file can exceed 350 MB uncompressed."""
    with ZipFile(path) as z:
        require(z.namelist() == [base + ".xml"], "ESMA file or number of parts has changed")
        entry = z.infolist()[0]
        require(entry.file_size <= 512 * 1024**2, "review XML size")
        meta = {}
        with z.open(entry) as src:
            parts = etree.iterparse(
                src,
                events=("end",),
                tag=("{*}BizMsgIdr", "{*}CreDt", "{*}MsgDefIdr", "{*}RptHdr", tag),
                resolve_entities=False,
                no_network=True,
                load_dtd=False,
            )
            for _, e in parts:
                local = etree.QName(e).localname
                if local == "RptHdr":
                    stamp = e.findtext("{*}RptgPrd/{*}Dt") or e.findtext(
                        "{*}RptgPrd/{*}FrDtToDt/{*}FrDt"
                    )
                    require(
                        stamp == day and e.findtext("{*}RptgNtty/{*}NtlCmptntAuthrty") == "EU",
                        "publication date or scope",
                    )
                    require(
                        meta.get("BizMsgIdr") == base
                        and meta.get("CreDt", "").startswith(day)
                        and meta["CreDt"].endswith("Z")
                        and meta["MsgDefIdr"] + "}" in tag,
                        "business header",
                    )
                    require(base not in headers, "duplicate ESMA message")
                    headers[base] = meta["CreDt"]
                elif e.tag != tag:
                    require(local not in meta, "multiple headers")
                    meta[local] = e.text
                else:
                    require(base in headers, "row before header")
                    yield e
                    e.clear()
                    while e.getprevious() is not None:
                        del e.getparent()[0]
            require(
                parts.root is not None and not parts.root.getroottree().docinfo.doctype,
                "no document type expected",
            )


def read_reference(node):
    g = node.find(REF + "FinInstrmGnlAttrbts")
    v = node.find(REF + "TradgVnRltdAttrbts")
    t = node.find(REF + "TechAttrbts")
    isin, mic = g.findtext(REF + "Id"), v.findtext(REF + "Id")
    row = Details(
        intern(node.findtext(REF + "Issr")),
        intern(g.findtext(REF + "ClssfctnTp")),
        intern(v.findtext(REF + "FrstTradDt")),
        intern(v.findtext(REF + "TermntnDt", "")),
        intern(g.findtext(REF + "NtnlCcy")),
        intern(t.findtext(REF + "RlvntTradgVn")),
        intern(t.findtext(REF + "PblctnPrd/" + REF + "FrDt")),
    )
    require(
        len(isin) == 12
        and len(mic) == 4
        and row.cfi.startswith("E")
        and len(row.reference) == 4
        and len(row.notional) == 3
        and len(row.published_from) == 10
        and row.admission.endswith("Z")
        and (not row.termination or row.termination.endswith("Z")),
        "review E file fields",
    )
    return (intern(isin), intern(mic)), row


def use_date(detail, day):
    """Check only the venue admission/expiry date span. The final day is inclusive."""
    return detail.admission[:10] <= day and (
        not detail.termination or day <= detail.termination[:10]
    )


def snapshot(paths, day, headers):
    records = {}
    day_key = day.replace("-", "")
    part_counts = []
    for part in (1, 2):
        before = len(records)
        name = f"FULINS_E_{day_key}_0{part}of02"
        for e in xml_rows(paths[f"firds_{day_key}_{part}"], name, REF + "RefData", day, headers):
            key, record = read_reference(e)
            require(key not in records, "duplicate ISIN/MIC")
            require(record.published_from <= day, "future publication")
            records[key] = record
        part_counts.append(len(records) - before)
    require(min(part_counts) > 0, "no FIRDS records")
    stats = {
        "parts": part_counts,
        "pairs": len(records),
        "isins": len({k[0] for k in records}),
        "markets": len({k[1] for k in records}),
        "issuer_ids": len({d.issuer for d in records.values()}),
        "cfi_first_two": dict(Counter(d.cfi[:2] for d in records.values())),
        "pre_1970_admission": sum(d.admission < "1970" for d in records.values()),
        "termination_present": sum(bool(d.termination) for d in records.values()),
    }
    return records, stats


def changes(old, new):
    added = Counter()
    for key, d in new.items():
        if key in old:
            continue
        added["pairs"] += 1
        if d.admission[:10] < ASOF:
            added["admission_before_earlier_snapshot"] += 1
            added["also_published_later"] += int(d.published_from > ASOF)
    changed = Counter()
    some = 0
    for key, d in old.items():
        other = new.get(key)
        if other is None or d == other:
            continue
        some += int(d[:-1] != other[:-1])
        for i, k in enumerate(Details._fields):
            changed[k] += int(d[i] != other[i])
    return {
        "added": dict(added),
        "lost": sum(k not in new for k in old),
        "common_pairs_with_selected_content_change": some,
        "changed_by_field_including_publication": dict(changed),
    }


def test_cases(paths):
    result = {}
    for symbol in CANDIDATES:
        cik, series, _, country, currency = COUNTRY_FUNDS[symbol]
        original = holdings.extract(paths["intl_" + symbol.lower()], cik, series, ASOF)
        used = [r for r in original if international.assess(r, currency)[0] == "used"]
        ids = set(holdings.id_map(used))
        require(len(ids) == len(used), "test case without unique ISIN")
        result[symbol] = (ids, country, currency)
    return result


def venue_matches(rows, venue, cur):
    return {
        "hits": len(rows),
        "date_span_includes_friday": sum(use_date(q, PREV) for q in rows),
        "notional_codes": dict(Counter(q.notional for q in rows)),
        "notional_not_fund_row_currency": sum(q.notional != cur for q in rows),
        "same_as_reference_mic": sum(q.reference == venue for q in rows),
    }


def coverage(cases, records):
    all_ids = set.union(*(v[0] for v in cases.values()))
    by_id = defaultdict(list)
    for (isin, mic), detail in records.items():
        if isin in all_ids:
            by_id[isin].append((mic, detail))
    out = {}
    for symbol, (ids, country, cur) in cases.items():
        venues = (CANDIDATES[symbol], *DIAGNOSTICS.get(symbol, ()))
        counts = [len(by_id[k]) for k in ids]
        require(counts, "no test cases")
        out[symbol] = {
            "isin_rows": len(ids),
            "different_prefix": sum(not i.startswith(country) for i in ids),
            "matching_any": sum(x > 0 for x in counts),
            "total_matched_rows": sum(counts),
            "multiple_mics": sum(x > 1 for x in counts),
            "matches_min_median_max": [min(counts), median(counts), max(counts)],
            "multiple_admission_dates": sum(
                len({row.admission[:10] for _, row in by_id[k]}) > 1 for k in ids
            ),
            "mics": {
                mic: venue_matches([records[k, mic] for k in ids if (k, mic) in records], mic, cur)
                for mic in venues
            },
        }
    return out


def transparency(path, headers, day=ASOF):
    """Retain every ISIN for coverage, but link only full-calendar 2018 YEAR statistics."""
    ns = "{urn:iso:std:iso:20022:tech:xsd:DRAFT6auth.044.001.01}" if day <= "2019-09-28" else TRANS
    totals = Counter()
    all_ids = Counter()
    selected = {}
    occurrences = Counter()
    key = day.replace("-", "")
    name = f"DLTECR_{key}_1of1" if day in ANNOUNCEMENTS else f"FULECR_{key}_E_1of1"
    for r in xml_rows(path, name, ns + "EqtyTrnsprncyData", day, headers):
        isin = r.findtext(ns + "Id")
        method = r.findtext(ns + "Mthdlgy")
        require(isin and method and len(isin) == 12, "FITRS key")
        totals[method] += 1
        all_ids[isin] += 1
        if method != "YEAR":
            continue
        period = r.find(ns + "RptgPrd/" + ns + "FrDtToDt")
        if (
            period.findtext(ns + "ToDt") != "2018-12-31"
            or period.findtext(ns + "FrDt") != "2018-01-01"
        ):
            continue
        occurrences[isin] += 1
        liquid = r.findtext(ns + "Lqdty")
        venue = r.findtext(ns + "RlvntMkt/" + ns + "Id")
        amt = r.find(ns + "Sttstcs/" + ns + "AvrgDalyTrnvr")
        require(liquid in ("false", "true"), "invalid liquid indicator")
        if amt is not None:
            require(amt.get("Ccy") == "EUR" and Decimal(amt.text) >= 0, "review YEAR turnover")
        row = (
            liquid == "true",
            venue,
            None if amt is None else Decimal(amt.text),
            r.findtext(ns + "FinInstrmClssfctn"),
        )
        # Repeated keys are kept out of all paired results, even if their fields agree.
        if occurrences[isin] == 1:
            selected[isin] = row
        else:
            selected.pop(isin, None)
    require(selected, "expected calendar-year turnover observations")
    return totals, all_ids, selected, {k: v for k, v in occurrences.items() if v > 1}


def trade_stats(cases, trans):
    totals, counts, annual, repeats = trans
    results = {}
    for sym, (ids, _, _) in cases.items():
        subset = [annual[i] for i in ids if i in annual]
        amounts = [r[2] for r in subset if r[2] is not None]
        results[sym] = {
            "rows_all_periods": sum(counts[i] for i in ids),
            "isins_with_any_record": len(ids & counts.keys()),
            "year_2018": len(subset),
            "instrument_type": dict(Counter(r[3] for r in subset)),
            "liquid_in_annual_file": sum(r[0] for r in subset),
            "liquidity_market_mics": dict(Counter(r[1] or "missing" for r in subset)),
            "nonmissing_amounts": len(amounts),
            "eur_daily_turnover_min_median_max": [
                str(x.quantize(Decimal("0.01")))
                for x in (min(amounts), median(amounts), max(amounts))
            ]
            if amounts
            else [],
        }
    return {
        "by_method": dict(totals),
        "all_isins": len(counts),
        "year_2018": len(annual),
        "ambiguous_keys_excluded": len(repeats),
        "missing_market_year_2018": sum(not r[1] for r in annual.values()),
        "missing_amount_year_2018": sum(r[2] is None for r in annual.values()),
        "funds": results,
    }


def notices(path, ids, reference):
    """Parent notices only. Do not interpret 'timestamp' as historical public availability."""
    root = etree.parse(str(path), etree.XMLParser(resolve_entities=False, no_network=True))
    require(not root.docinfo.doctype, "unexpected SARIS doctype")
    table = root.find("result")
    require(
        table is not None
        and table.get("start") == "0"
        and len(table) == int(table.get("numFound")) > 0
        and table.get("numFoundExact") == "true",
        "partial ESMA response",
    )
    categories, actions = Counter(), Counter()
    item_ids, primary, pairs = set(), set(), set()
    multi = without_end = 0
    indexed = set()
    for doc in table:
        vals = {el.get("name"): el.text for el in doc if el.tag in {"str", "date"}}
        key = vals["id"]
        require(
            key not in item_ids and vals["type_s"] == "parent" and vals["status"] == "Validated",
            "duplicate, child or provisional action",
        )
        item_ids.add(key)
        when = datetime.fromisoformat(vals["effectiveFrom"])
        require(
            date(2019, 10, 1) <= when.date() <= date(2019, 12, 31)
            and vals["effectiveFrom"].endswith("Z"),
            "event start date",
        )
        if "effectiveTo" in vals:
            require(datetime.fromisoformat(vals["effectiveTo"]) >= when, "reversed action dates")
        elif vals["actionType"] == "Suspension":
            without_end += 1
        code = vals["instrumentIdentifier"]
        venues = [e.text for e in doc.findall("arr[@name='markets']/str")]
        require(
            len(code) == 12 and venues and all(len(v) == 4 for v in venues), "review event scope"
        )
        primary.add(code)
        categories[vals["category"]] += 1
        actions[vals["actionType"]] += 1
        pairs.update((code, v) for v in venues)
        multi += int(len(venues) > 1)
        indexed.add(when.date() == datetime.fromisoformat(vals["timestamp"]).date())
    return {
        "actions": len(item_ids),
        "primary_ids": len(primary),
        "categories": dict(categories),
        "action_types": dict(actions),
        "multi_venue_rows": multi,
        "unique_instrument_venue": len(pairs),
        "suspensions_without_end": without_end,
        "distinct_pairs_also_in_earlier_e_file": sum(key in reference for key in pairs),
        "unique_fund_ids_in_primary": len(primary & ids),
        "all_index_timestamps_differ_from_effective_day": indexed == {False},
    }


def compare_annual(baseline, other, ids):
    """Compare only paired, populated fields. Schema omissions are counted separately."""
    matched = ids & baseline.keys() & other.keys()
    details = {}
    for i, attr in enumerate(("liquid", "liquidity_market", "daily_turnover", "instrument_type")):
        pairs = [(baseline[k][i], other[k][i]) for k in matched]
        valid = [(x, y) for x, y in pairs if x is not None and y is not None]
        details[attr] = {
            "comparable": len(valid),
            "different": sum(x != y for x, y in valid),
        }
    ratios = [
        baseline[k][2] / other[k][2]
        for k in matched
        if baseline[k][2] is not None and other[k][2] is not None and other[k][2] > 0
    ]
    max_id = max(
        (k for k in ids & baseline.keys() if baseline[k][2] is not None),
        key=lambda k: (baseline[k][2], k),
    )
    value = other[max_id][2] if max_id in other else None
    return {
        "matching_2018_year": len(ids & other.keys()),
        "matched_in_both": len(matched),
        "only_in_this_file": len((ids & other.keys()) - baseline.keys()),
        "fields": details,
        "november_over_this_amount": {
            "defined": len(ratios),
            "above_one": sum(q > 1 for q in ratios),
            "above_two": sum(q > 2 for q in ratios),
            "min_median_max": [
                str(x.quantize(Decimal("0.000001")))
                for x in (min(ratios), median(ratios), max(ratios))
            ]
            if ratios
            else [],
        },
        "amount_for_largest_november_observation": None if value is None else str(value),
    }


def vintages(paths, headers, cases, base, dates):
    ids = set.union(*(v[0] for v in cases.values()))
    require(len(ids) == sum(len(v[0]) for v in cases.values()), "fund test cases overlap")
    output = {}
    slices = {}
    for d in dates:
        key = "fitrs_" + d.replace("-", "")
        alt = base if d == ASOF else transparency(paths[key], headers, d)
        slices[d] = {k: alt[2][k] for k in ids & alt[2].keys()}
        output[d] = {
            "file_rows": sum(alt[0].values()),
            "year_records_2018_nonrepeated": len(alt[2]),
            "ambiguous_keys_excluded": len(alt[3]),
            "rows_with_ambiguous_keys": sum(alt[3].values()),
            "funds_affected_by_duplicate_key_isins": len(ids & alt[3].keys()),
            **compare_annual(base[2], alt[2], ids),
        }
    return output, slices


def event_detail(old, delta, new):
    """Compare adjacent full files, then identify which differences the delta accounts for."""
    shared = old.keys() & new.keys()
    events = delta.keys() & shared
    pairs = {k for k in shared if old[k][2] is not None and new[k][2] is not None}
    changed = {k for k in pairs if old[k][2] != new[k][2]}
    return {
        "common": len(shared),
        "matched_delta": len(events),
        "only_in_delta": len(delta.keys() - shared),
        "comparable_turnover": len(pairs),
        "changed_turnover": len(changed),
        "increased_turnover": sum(old[k][2] < new[k][2] for k in changed),
        "changed_also_in_delta": len(changed & events),
        "changed_liquid": sum(old[k][0] != new[k][0] for k in shared),
        "changed_liquidity_mic_including_missing": sum(old[k][1] != new[k][1] for k in shared),
        "delta_different_from_next_full_first_three_fields": sum(
            delta[k][:3] != new[k][:3] for k in events
        ),
    }


def follow_up(paths, headers, cases, slices):
    """Exploratory dates selected after examining the registered comparisons."""
    ids = set.union(*(v[0] for v in cases.values()))
    profiles = {}
    for day in SUPPLEMENTARY:
        key = "fitrs_" + day.replace("-", "")
        counts, _, annual, repeated = transparency(paths[key], headers, day)
        slices[day] = {k: annual[k] for k in ids & annual.keys()}
        profiles[day] = {
            "delta": day in ANNOUNCEMENTS,
            "rows": sum(counts.values()),
            "in_cohort": len(slices[day]),
            "ambiguous_in_cohort_excluded": len(ids & repeated.keys()),
        }
    full_dates = sorted(d for d in slices if d not in ANNOUNCEMENTS)
    pairs = {}
    for first, last in pairwise(full_dates):
        a, b = slices[first], slices[last]
        pairs[f"{first} to {last}"] = {
            "added": len(b.keys() - a.keys()),
            "lost": len(a.keys() - b.keys()),
            "shared": len(a.keys() & b.keys()),
            "different_first_three_fields": sum(b[k][:3] != a[k][:3] for k in a.keys() & b.keys()),
        }
    return {
        "supplemental_inputs": profiles,
        "adjacent_snapshots": pairs,
        "announcement_dates": {
            day: event_detail(slices[first], slices[day], slices[last])
            for day, (first, last) in ANNOUNCEMENTS.items()
        },
    }


def audit(paths):
    plan = json.loads(PLAN.read_bytes())
    require(
        plan["venues"] == CANDIDATES and plan["dates"] == [ASOF, OTHER], "review European sample"
    )
    cases = test_cases(paths)
    headers = {}
    a, summary = snapshot(paths, ASOF, headers)
    b, later = snapshot(paths, OTHER, headers)
    diff = changes(a, b)
    del b
    funds = coverage(cases, a)
    base = transparency(paths["fitrs_20191130"], headers)
    fitrs = trade_stats(cases, base)
    sensitivity, slices = vintages(
        paths, headers, cases, base, plan["after_first_read"]["vintages"]
    )
    exploratory = follow_up(paths, headers, cases, slices)
    saris = notices(paths["saris_2019q4"], set.union(*(v[0] for v in cases.values())), a)
    return {
        "source": "ESMA Registers and SEC. All counts and comparisons transformed by the project.",
        "plan_sha256": digest(PLAN),
        "file_creation_utc": headers,
        "firds": {ASOF: summary, OTHER: later},
        "matched_to_earlier_snapshot": funds,
        "week_apart": diff,
        "fitrs": fitrs,
        "repeated_2018_statistics": sensitivity,
        "exploratory_revision_dates": exploratory,
        "saris": saris,
    }
