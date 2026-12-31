"""Source a predetermined set of actual filings, not representative trading prices."""

from collections import defaultdict
from decimal import Decimal as D
from urllib.parse import urljoin
from xml.etree import ElementTree as ET

from lxml import html

from .filings import accepted
from .mark_inputs import Mark
from .mark_statistics import canadian_cases, combine, in_bp
from .sources import filing_index, require


def selection(centers, bases, us, choices, closes, reports, fx_accessions):
    ca, largest = canadian_cases(centers, bases)
    check = defaultdict(list)
    roles = {}
    for case, rows in ca.items():
        key = rows[0][1]
        left = "USD" if case == "max_pair" else rows[0][2]
        reference = centers[key, "CAD"]["median"] if case == "max_pair" else bases[key].mark.price
        delta = in_bp(centers[key, left]["median"], reference)
        roles[case] = {
            "ewc_label": bases[key].issuer,
            "median_deviation_bp": str(round(delta, 5)),
            "accessions": {c: a for a, k, c in rows},
        }
        for a, k, c in rows:
            check[a].append((case, k, c))
    for sym, (_, _, a) in choices.items():
        check[a].append(("max_" + sym, sym, "USD"))
    for (a, sym, c), m in us.items():
        if abs(in_bp(m.price, closes[reports[a].date, sym])) > 25:
            check[a].append(("us_over_25bp", sym, c))
    for a in fx_accessions:
        check[a].append(("cad_low_rate", None, "CAD"))
    return check, roles, [bases[k].issuer for k in largest]


def original_identity(paths, a, r):
    idx = paths[a + "_index"]
    acc = accepted(idx, a)
    root = ET.parse(paths[a + "_xml"]).getroot()
    gen = root.find(".//{*}genInfo")
    require(
        gen is not None
        and int(gen.findtext("{*}regCik")) == r.cik
        and gen.findtext("{*}seriesId") == r.series
        and gen.findtext("{*}repPdDate") == str(r.date)
        and root.findtext(".//{*}submissionType") == r.form == "NPORT-P",
        "original filing identity/date changed",
    )
    page = html.fromstring(idx.read_bytes())
    filed = page.xpath('//*[normalize-space(text())="Filing Date"]/following-sibling::*[1]/text()')
    require(filed == [str(r.filed)], "filing date conflict")
    links = page.xpath("//a/@href")
    url = filing_index(r.cik, a)
    xml = url.rsplit("/", 1)[0] + "/primary_doc.xml"
    require(sum(urljoin(url, link) == xml for link in links) == 1, "index and original differ")
    return root, acc


def original_rows(root, targets, anchors):
    existing = defaultdict(list)
    labels = {}
    for row in root.findall(".//{*}invstOrSec"):
        tag = row.find("{*}identifiers/{*}isin")
        key = anchors.get(row.findtext("{*}cusip"))
        if key is None and tag is not None:
            key = tag.get("value")
        fx = row.find("{*}currencyConditional")
        c = fx.get("curCd") if fx is not None else row.findtext("{*}curCd")
        if (key, c) not in targets:
            continue
        require(
            row.findtext("{*}units") == "NS"
            and row.findtext("{*}payoffProfile") == "Long"
            and row.findtext("{*}isRestrictedSec") == "N"
            and row.findtext("{*}fairValLevel") == "1"
            and row.find("{*}derivativeInfo") is None,
            "original share flags differ",
        )
        issuer = row.findtext("{*}name")
        require(
            issuer and labels.setdefault((key, c), issuer) == issuer, "issuer missing or ambiguous"
        )
        m = Mark(
            D(row.findtext("{*}balance")),
            D(row.findtext("{*}valUSD")),
            D(fx.get("exchangeRt")) if fx is not None and c == "CAD" else None,
        )
        existing[key, c].append(m)
    observed = {k: combine(v) for k, v in existing.items()}
    require(observed == targets, "original amounts or FX differ from extract")
    return labels


def verify(paths, check, reports, ca, us, anchors, closes):
    out = {}
    roots = {}
    for a, items in sorted(check.items()):
        r = reports[a]
        root, ts = original_identity(paths, a, r)
        roots[a] = root
        targets = {(k, c): m for group in (ca, us) for (acc, k, c), m in group.items() if acc == a}
        labels = original_rows(root, targets, anchors)
        low = sum(c == "CAD" and m.rate is not None and m.rate < 1 for (_, c), m in targets.items())
        cases = {}
        for role, k, c in items:
            if k is None:
                require(low > 0, "missing low exchange rate")
                continue
            require((k, c) in targets, "missing representative")
            case = {"xml_issuer": labels[k, c], "currency": c}
            if k in anchors.values():
                case["vs_close_bp"] = str(round(in_bp(targets[k, c].price, closes[r.date, k]), 6))
            cases[role] = case
        out[a] = {
            "cik": r.cik,
            "series": r.series,
            "report_date": str(r.date),
            "filed": str(r.filed),
            "accepted_et": ts.isoformat(),
            "checked_combinations": len(targets),
            "low_fx_rate_combinations": low,
            "purposes": sorted(x[0] for x in items),
            "representatives": cases,
        }
    return out, roots
