"""Quarterly snapshots from two already identified funds. No price path or strategy."""

import itertools
import json
import re
from collections import Counter
from datetime import date

from . import filings, fund_benchmarks, momentum_holdings, removal_inputs, weight_path
from .reading_inputs import checked
from .sector_links import valid_isin
from .sources import (
    MB,
    MOMENTUM_ETFS,
    MOMENTUM_REPORTS,
    REFERENCE,
    ROOT,
    URLS,
    filing_index,
    require,
)

PLAN = ROOT / "spec/holdings_frequency.json"
REPORT = ROOT / "evidence/holdings_frequency.json"
DATES = ("2020-04", "2020-07", "2020-10", "2021-01", "2021-04", "2021-07")
ADD = {
    "amom_2021-04-30": ("pf_aapr", "0001752724-21-133389"),
    "amom_2021-07-30": ("pf_ajul", "0001752724-21-206556"),
    "mtum_2021-04-30": ("pf_mapr", "0001752724-21-141244"),
    "mtum_2021-07-31": ("pf_mjul", "0001752724-21-210962"),
}
ANNUAL = {
    "amom": ("pf_ann", "0001213900-21-035250", "2021-04-30"),
    "mtum": ("pf_mnn", "0001193125-21-288828", "2021-07-31"),
}


def primary(shared, name, fetch, hashes):
    meta = shared[name]
    require(meta["url"] == URLS[name], "unrelated primary file")
    hashes[name] = meta["sha256"]
    return checked(meta, 20 * MB, fetch)


def extra(src, fund, name, acc, period, annual):
    cik, series, cl = MOMENTUM_ETFS[fund]
    url = filing_index(cik, acc)
    idx = src.file(name + "_idx", url, 3 * MB)
    dt = filings.index_date(idx, acc, "Period of Report")
    stamp = filings.accepted(idx, acc)
    filed = filings.index_date(idx, acc, "Filing Date")
    require(
        str(dt) == period and dt < stamp.date() <= filed <= date(2021, 12, 31),
        "filing date conflict",
    )
    content = momentum_holdings.content(idx)
    require(
        series in content
        and cl in content
        and fund.upper() in content
        and ("Form N-CSR - " if annual else "Form NPORT-P - ") in content,
        "unexpected series",
    )
    main = removal_inputs.primary(idx, url)
    doc = src.file(name, main, 64 * MB if annual else 20 * MB)
    return idx, doc, stamp


def identities(root, book):
    codes = {}
    other = Counter()
    for r in root.findall(".//{*}invstOrSec"):
        kind = r.findtext("{*}assetCat")
        side = r.findtext("{*}payoffProfile")
        if (kind, side) != ("EC", "Long"):
            other[str(kind) + "/" + str(side)] += 1
            continue
        i = r.find("{*}identifiers/{*}isin").get("value")
        require(valid_isin(i) and i not in codes, "ambiguous or invalid ISIN")
        name = " ".join((r.findtext("{*}name") or "").upper().split())
        lei = r.findtext("{*}lei") or ""
        if not re.fullmatch(r"[0-9A-Z]{18}\d{2}", lei) or lei == "0" * 20:
            lei = None
        codes[i] = {"name": name, "lei": lei}
    require(book.keys() == codes.keys(), "wrong identifiers")
    return codes, dict(other)


def fund_books(fund, src, fetch, hashes, main):
    spec = json.loads(PLAN.read_bytes())
    require(tuple(spec["dates"]) == DATES, "different quarters")
    series, cl, year = spec["panels"][fund]
    require(
        (series, cl) == MOMENTUM_ETFS[fund][1:] and ANNUAL[fund][2][:7] == year,
        "changed fiscal window",
    )
    frozen = main["checks"]["momentum_fund_holdings"]["filings"]
    observed = {}
    older = {}
    timing = {}
    amendments = []
    for key in sorted({**MOMENTUM_REPORTS, **ADD}):
        if not key.startswith(fund + "_"):
            continue
        name = "momentum_" + key
        period = key.split("_")[1].removesuffix("A")
        if key in ADD:
            label, acc = ADD[key]
            idx, doc, _ = extra(src, fund, label, acc, period, False)
        else:
            acc = MOMENTUM_REPORTS[key]
            idx = primary(main["sources"], name + "_index", fetch, hashes)
            doc = primary(main["sources"], name, fetch, hashes)
        summary, (positions, nav, xml, t) = momentum_holdings.read(
            {name: doc, name + "_index": idx}, key, acc
        )
        require(t.date() <= date(2021, 12, 31), "late report")
        if key.endswith("A"):
            first, original_net, stamp = older[period]
            require(first == positions and nav == original_net and stamp < t, "change of sleeve")
            amendments.append(acc)
            continue
        if key not in ADD:
            require(frozen[key] == summary, "old position summary changed")
        require(period[:7] not in observed, "duplicate quarter")
        identities_, other = identities(xml, positions)
        observed[period[:7]] = (
            weight_path.weights({i: z[1] for i, z in positions.items()}),
            identities_,
        )
        older[period] = (positions, nav, t)
        timing[period] = {
            "accession": acc,
            "accepted_et": summary["accepted_et"],
            "lag_days": summary["lag_calendar_days"],
            "equities": len(positions),
            "other": other,
            "missing_lei": sum(r["lei"] is None for r in identities_.values()),
            "equity_pct_nav": summary["pct_of_net_by_value"],
            "largest_weight_error_pp": summary["max_percentage_point_gap"],
        }
    require(tuple(observed) == DATES, "incomplete panel")
    adjacent = {}
    for l, r in itertools.pairwise(DATES):
        a, left = observed[l]
        b, right = observed[r]
        adjacent[l + "_to_" + r] = {
            **weight_path.change(a, b),
            "watch": weight_path.possible_link(left, right),
        }
    end = DATES.index(year)
    fiscal = DATES[end - 4 : end + 1]
    require(len(fiscal) == 5 and fiscal[0][5:] == fiscal[-1][5:], "wrong fiscal window")
    states = [observed[q] for q in fiscal]
    y = weight_path.year([q[0] for q in states])
    y["watch_first_last"] = weight_path.possible_link(states[0][1], states[-1][1])
    y["dates"] = [p for p in timing if p[:7] in fiscal]
    y["ncen"] = fund_benchmarks.commission(
        primary(main["sources"], "ncen_" + fund + "_2021", fetch, hashes), fund, ANNUAL[fund][2]
    )
    return {
        "reports": timing,
        "amendments_checked": amendments,
        "adjacent": adjacent,
        "fiscal_year": y,
    }


def inputs(meta, fetch):
    src = removal_inputs.Sources(meta, fetch)
    shared = {}
    main = json.loads(REFERENCE.read_bytes())
    books = {k: fund_books(k, src, fetch, shared, main) for k in ANNUAL}
    annual = {}
    for fund, (name, acc, period) in ANNUAL.items():
        _, doc, t = extra(src, fund, name, acc, period, True)
        annual[fund] = (doc, t)
    require(set(src.used) == set(meta), "unexpected extra files")
    return books, annual, shared
