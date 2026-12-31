"""Verify issuer, periods, units and document locators for bounded EPS record reviews."""

import re
import unicodedata
from datetime import date, datetime
from decimal import Decimal as D

from lxml import etree, html

from . import eps_frame as frame
from . import eps_package as pack
from . import filings, removal_inputs
from . import reading_crosscheck as cr
from .sources import MB, filing_index, require

X = cr.X
NS_VERSION = r"20\d\d(?:-\d\d-\d\d)?"


def document_urls(path, row):
    cik, acc = row["cik"], row["accession"]
    listing = filing_index(cik, acc)
    return {
        "xml": cr.instance_url(path, cik, acc),
        "doc": removal_inputs.primary(path, listing),
    }


def cover(page, row, package=None):
    acc = row["accession"]
    require(page is not None or package is not None, "missing cover")
    if page is not None:
        accepted = filings.accepted(page, acc)
        filed = filings.index_date(page, acc, "Filing Date")
        target = filings.index_date(page, acc, "Period of Report")
    stamp = None
    if package is not None:
        timing = pack.header(package, row)
        if page is not None:
            require((accepted, filed, target) == timing[:3], "EDGAR index versus header")
        accepted, filed, target, stamp = timing
    as_filed = date.fromisoformat(row["filed"])
    require(target.year == as_filed.year and target <= filed, "wrong reporting year")
    return {
        "index_available": page is not None,
        "package_header_stamp": stamp,
        "fsd_filed": str(as_filed),
        "fsd_minus_filed_days": (as_filed - filed).days,
        "accepted_et": accepted.isoformat(),
        "filed": str(filed),
        "reported_end": str(target),
        "fsd_minus_index_seconds": int(
            (
                datetime.fromisoformat(row["accepted"]) - accepted.replace(tzinfo=None)
            ).total_seconds()
        ),
        "days_after_actual_end": (filed - target).days,
    }


def valid_unit(x, units, group):
    unit = units[x.get("unitRef")]
    if group == "eps":
        cr.verify_unit(unit)
    else:
        require(
            group == "shares"
            and len(unit) == 1
            and unit[0].tag == X + "measure"
            and cr.measure(unit[0]) == cr.SHARES,
            "wrong unit for share count",
        )


def identity(root, cs, cik):
    def primary(label):
        values = {}
        for x in root.findall("{*}" + label):
            if not re.fullmatch(
                r"https?://xbrl.sec.gov/dei/" + NS_VERSION, etree.QName(x).namespace or ""
            ):
                continue
            context = cs[x.get("contextRef")]
            if cr.issuer(context) == cik and not cr.separate(context):
                values[(x.text or "").strip()] = 1
        require(len(values) == 1, "no unique DEI " + label)
        return next(iter(values))

    require(int(primary("EntityCentralIndexKey")) == cik, "wrong issuer")
    require(
        primary("DocumentType") == "10-Q" and primary("DocumentFiscalPeriodFocus") == "Q2",
        "wrong form",
    )
    return date.fromisoformat(primary("DocumentPeriodEndDate"))


def evidence(path, cik, target):
    parser = etree.XMLParser(no_network=True, resolve_entities=False)
    tree = (
        etree.fromstring(path, parser).getroottree()
        if isinstance(path, bytes)
        else etree.parse(str(path), parser)
    )
    root = tree.getroot()
    require(root.tag == X + "xbrl" and not tree.docinfo.doctype, "unexpected XML")
    cs = cr.elements(root, "context")
    units = cr.elements(root, "unit")
    end = identity(root, cs, cik)
    require(end == target, "DEI versus index period")
    found = {name: [] for name in frame.METRICS}
    for tag, (group, _) in frame.MEASURES.items():
        for x in root.findall("{*}" + tag):
            if not re.fullmatch(
                r"https?://fasb.org/us-gaap/" + NS_VERSION, etree.QName(x).namespace or ""
            ):
                continue
            c = cs[x.get("contextRef")]
            if cr.issuer(c) != cik or cr.separate(c) or not (x.text or "").strip():
                continue
            period = c.find(X + "period")
            last = date.fromisoformat(period.findtext(X + "endDate"))
            if last.year not in (end.year - 1, end.year):
                continue
            if abs((date(last.year, 6, 30) - last).days) > 15:
                continue
            first = date.fromisoformat(period.findtext(X + "startDate"))
            if not 80 <= (last - first).days + 1 <= 100:
                continue
            valid_unit(x, units, group)
            v = D(x.text.strip())
            require(v.is_finite(), "non-finite XML value")
            name = group if last.year == end.year else "comparative_" + group
            found[name].append(
                {
                    "from": str(first),
                    "through": str(last),
                    "value": str(v),
                    "id": x.get("contextRef"),
                    "decimals": x.get("decimals"),
                }
            )
    return found


def compare(expected, items):
    facts = {(r["from"], r["through"], D(r["value"])) for r in items}
    if not facts:
        return "both_absent" if expected is None else "not_located"
    if len(facts) > 1:
        if expected is not None and interval(items) and D(expected) in {x[2] for x in facts}:
            for r in items:
                places = r.get("decimals") or ""
                tolerance = D(0)
                if re.fullmatch(r"-?[0-9]{1,2}", places):
                    tolerance = D(10) ** -int(places) / 2
                if abs(D(r["value"]) - D(expected)) > tolerance:
                    return "ambiguous"
            return "multiple_rounding_compatible"
        return "ambiguous"
    if expected is None:
        return "only_in_original"
    return "agrees" if next(iter(facts))[2] == D(expected) else "differs"


def interval(items):
    values = {(x["from"], x["through"]) for x in items}
    if len(values) == 1:
        return next(iter(values))
    return None


def plain(value):
    return " ".join(unicodedata.normalize("NFKC", value).split())


def page_text(path):
    doc = html.fromstring(
        path if isinstance(path, bytes) else path.read_bytes(),
        parser=html.HTMLParser(no_network=True),
    )
    for node in doc.xpath('//script|//style|//noscript|//*[local-name()="ix:header"]'):
        node.drop_tree()
    for node in doc.xpath("//*[@style]"):
        if (
            re.search(r"display\s*:\s*none", node.get("style"), re.IGNORECASE)
            and node.getparent() is not None
        ):
            node.drop_tree()
    rows = [
        plain(" ".join(t.text_content() for t in tr.xpath("./td|./th"))) for tr in doc.xpath("//tr")
    ]
    return plain(" ".join(doc.itertext())), rows


def label(row):
    acc = row["accession"]
    require(
        type(row["cik"]) is int
        and 0 < row["cik"] < 10**10
        and re.fullmatch(r"\d{10}-\d{2}-\d{6}", acc, re.ASCII),
        "invalid filer",
    )
    return "epsv_" + acc.replace("-", "")


def verify(meta, key, row, fetch):
    require(key == label(row), "incorrect source prefix")
    src = removal_inputs.Sources(meta, fetch)
    acc = row["accession"]
    url = filing_index(row["cik"], acc)
    idx, raw, xml, doc = None, None, None, None
    if acc != pack.NO_INDEX:
        idx = src.file(key + "_idx", url, 2 * MB)
        urls = document_urls(idx, row)
        doc = src.file(key + "_doc", urls["doc"], 35 * MB)
        if acc != pack.NO_INSTANCE_LINK:
            xml = src.file(key + "_xml", urls["xml"], 24 * MB)
    if acc in pack.PACKAGES:
        packet_url = url.removesuffix("-index.html") + ".txt"
        raw = src.file(key + "_full", packet_url, 40 * MB).read_bytes()
        name, primary = pack.extract(raw, "10-Q")
        if doc is None:
            doc = primary
        else:
            require(
                urls["doc"].endswith("/" + name) and page_text(doc)[1] == page_text(primary)[1],
                "package and linked filing rows disagree",
            )
        if xml is None:
            name, xml = pack.extract(raw, "EX-101.INS")
            if idx is not None:
                require(urls["xml"].endswith("/" + name), "package contains different XML")
    times = cover(idx, row, raw)
    facts = evidence(xml, row["cik"], date.fromisoformat(times["reported_end"]))
    verdict = {k: compare(row[k], v) for k, v in facts.items()}
    require(
        {k for k in meta if k.startswith(key + "_")} == set(src.used), "unexpected filing source"
    )
    return {"accession": acc, **times, "roles": verdict, "facts": facts}, doc
