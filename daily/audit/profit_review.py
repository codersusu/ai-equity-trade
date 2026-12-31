"""Follow the prespecified examples back to annual XBRL contexts and printed tables.

Page locations, reporting scales and special lines are a manual reading key for
these specific 18 filings. They must not be used to parse other issuers or dates.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from urllib.parse import urljoin

from lxml import etree, html

from . import filings, profitability
from .reading_crosscheck import (
    USD,
    X,
    elements,
    instance_url,
    issuer,
    measure,
    separate,
)
from .sources import PROFIT_EXAMPLES, URLS, filing_index, require

# Dollar scale, balance sheet header and assets, income statement header,
# revenues, cost, gross profit. Zero-based HTML tr positions, not row IDs
# from EDGAR. A dash in the filing is not interpreted as a zero.
LAYOUT = {
    "gp_729580_19": (1000, 258, 274, 314, 317, 318, 319),
    "gp_729580_20": (1000, 231, 247, 283, 286, 287, 288),
    "gp_1668105_19": (1000, 417, 432, 458, 462, 466, 467),
    "gp_1668105_20": (1000, 433, 449, 477, 481, 485, 486),
    "gp_917491_19": (1000, 412, 433, 460, 464, 468, 469),
    "gp_917491_20": (1000, 143, 160, 188, 192, 196, 197),
    "gp_1023364_19": (1000, 309, 323, 345, 350, 351, 353),
    "gp_1346302_19": (1000, 714, 725, 756, 758, 759, 760),
    "gp_1587523_19": (1000000, 413, 425, 353, 354, 355, 358),
    "gp_1618756_19": (1000000, 447, 460, 488, 492, 494, None),
    "gp_892537_19": (1000, 324, 337, 362, 363, 364, None),
    "gp_730272_19": (1000, 431, 448, 477, 482, 485, None),
    "gp_949852_19": (1, 199, 217, 238, 240, 242, 244),
    "gp_861878_19": (1000000, 585, 598, 542, 543, 544, 545),
    "gp_1682149_19": (1, 421, 432, 457, 459, 460, 461),
    "gp_354963_19": (1000, 922, 937, 964, 968, None, None),
    "gp_54480_19": (1000000, 534, 546, 485, 487, None, None),
    "gp_1683695_19": (1000, 419, 433, 457, 463, None, None),
}
LINES = {
    "assets": "total assets",
    "revenue": "revenues?|sales",
    "cost": "cost of",
    "gross": "gross profit",
}
# Extra lines account for these three discrepancies, not for unexamined filings.
EXTRA = {
    "gp_1023364_19": (352, "impairment", -1),
    "gp_1346302_19": (757, "grant income", 1),
    "gp_1587523_19": (357, "restructuring charges", -1),
}


def format_row(row):
    return [
        t
        for x in row.xpath("./td|./th")
        if (t := " ".join(x.text_content().replace("\u200b", " ").split()))
    ]


def column(header):
    # The year is taken from each statement, not assumed leftmost. One header
    # spans two distinct 2017 periods for predecessor/successor reporting.
    dates = [s for cell in format_row(header) if (s := re.search(r"(?:19|20)\d\d$", cell))]
    years = [d[0] for d in dates]
    require(years.count("2018") == 1, "missing or duplicate year column")
    return years.index("2018"), len(years)


def read_line(row, position, pattern, scale):
    cells = format_row(row)
    require(re.search(pattern, cells[0], re.IGNORECASE), "expected row label")
    values = " ".join(cells[1:]).replace("$", "").replace(",", "").replace(" )", ")").split()
    i, n = position
    require(
        len(values) == n and re.fullmatch(r"(?:\d+(?:\.\d+)?|\(\d+(?:\.\d+)?\))", values[i]),
        "ambiguous amount or column",
    )
    return Decimal(values[i].replace("(", "-").replace(")", "")) * scale


def printed(path, key):
    doc = html.fromstring(path.read_bytes(), parser=html.HTMLParser(no_network=True))
    rows = doc.xpath("//tr")
    scale, bh, a, ih, r, c, g = LAYOUT[key]
    bs, op = column(rows[bh]), column(rows[ih])
    amounts = {
        name: read_line(rows[i], bs if name == "assets" else op, LINES[name], scale)
        for name, i in zip(LINES, (a, r, c, g), strict=True)
        if i is not None
    }
    adjustment = None
    if key in EXTRA:
        num, pattern, direction = EXTRA[key]
        adjustment = direction * read_line(rows[num], op, pattern, scale)
        require(
            amounts["gross"] == amounts["revenue"] - amounts["cost"] + adjustment,
            "income statement does not reconcile",
        )
    return amounts, adjustment


def xml_matches(path, cik, end, facts):
    doc = etree.parse(str(path), etree.XMLParser(no_network=True, resolve_entities=False))
    root = doc.getroot()
    require(root.tag == X + "xbrl" and not doc.docinfo.doctype, "unexpected instance")
    contexts, units = elements(root, "context"), elements(root, "unit")
    for tag, expected in {
        "EntityCentralIndexKey": str(cik).zfill(10),
        "DocumentType": "10-K",
        "DocumentPeriodEndDate": end.isoformat(),
        "DocumentFiscalPeriodFocus": "FY",
    }.items():
        values = {
            x.text.strip()
            for x in root.findall("{*}" + tag)
            if re.fullmatch(
                r"http://xbrl.sec.gov/dei/20\d\d-\d\d-\d\d", etree.QName(x).namespace or ""
            )
            and issuer(contexts[x.get("contextRef")]) == cik
            and not separate(contexts[x.get("contextRef")])
        }
        require(values == {expected}, "inconsistent filing dates, type or issuer")
    for name, options in facts.items():
        require(len(options) == 1, "non-unique review fact")
        x = options[0]
        require(re.fullmatch(r"us-gaap/20\d\d", x.version), "unexpected taxonomy")
        seen = set()
        for value in root.findall("{*}" + x.tag):
            if not re.fullmatch(
                r"http://fasb.org/" + x.version + r"-\d\d-\d\d", etree.QName(value).namespace or ""
            ):
                continue
            ctx = contexts[value.get("contextRef")]
            if issuer(ctx) != cik or separate(ctx) or not (value.text or "").strip():
                continue
            period = ctx.find(X + "period")
            if name == "assets":
                if period.findtext(X + "instant") != "2018-12-31":
                    continue
            elif (period.findtext(X + "startDate"), period.findtext(X + "endDate")) != (
                "2018-01-01",
                "2018-12-31",
            ):
                continue
            unit = units[value.get("unitRef")]
            unit_nodes = unit.findall(X + "measure")
            require(
                len(unit) == len(unit_nodes) == 1 and measure(unit_nodes[0]) == USD,
                "expected dollars",
            )
            seen.add(Decimal(value.text.strip()))
        require(seen == {x.value}, f"2018 original fact mismatch: {x.tag}")
    return len(facts)


def verify(paths, key, observation):
    cik, accession, instance, _ = PROFIT_EXAMPLES[key]
    meta = observation.meta
    require(int(meta["cik"]) == cik and meta["adsh"] == accession, "review issuer or filing")
    index = paths[key + "_index"]
    require(
        instance_url(index, cik, accession) == URLS[key + "_xml"] and meta["instance"] == instance,
        "instance link",
    )
    page = html.fromstring(index.read_bytes(), parser=html.HTMLParser(no_network=True))
    hrefs = page.xpath(
        '//table[@summary="Document Format Files"]//tr[normalize-space(td[4])="10-K"]/td[3]/a/@href'
    )
    require(
        len(hrefs) == 1
        and urljoin(filing_index(cik, accession), hrefs[0].split("doc=")[-1]) == URLS[key + "_10k"],
        "annual report link",
    )
    when = filings.accepted(index, accession)
    date_filed = filings.index_date(index, accession, "Filing Date")
    end = filings.index_date(index, accession, "Period of Report")
    require(
        date_filed == date.fromisoformat(meta["filed"])
        and end == date.fromisoformat(meta["period"]),
        "filing or period did not share the FSD day label",
    )
    matches = xml_matches(paths[key + "_xml"], cik, end, observation.facts)
    reading, extra = printed(paths[key + "_10k"], key)
    require(
        reading == {k: observation.unique(k) for k in observation.facts},
        "printed values differ from tagged data",
    )
    return {
        "accepted_et": when.isoformat(),
        "filed": date_filed.isoformat(),
        "report_end": end.isoformat(),
        "source_facts_matched": matches,
        "printed_units_usd": LAYOUT[key][0],
        "label": {k: x[0].tag for k, x in observation.facts.items()},
        "usd": {k: format(v, "f") for k, v in reading.items()},
        "extra_line_effect_on_gross_usd": None if extra is None else format(extra, "f"),
    }


def audit(paths):
    report, population = profitability.extract(paths)
    sample = report["sample"]
    required = {acc for member in sample.values() for acc in member["accessions"]}
    require(
        {x[1] for x in PROFIT_EXAMPLES.values()} == required
        and len(PROFIT_EXAMPLES) == len(required)
        and LAYOUT.keys() == PROFIT_EXAMPLES.keys(),
        "review sample mismatch",
    )
    checks = {}
    for key, (cik, acc, _, _) in PROFIT_EXAMPLES.items():
        which = sample[str(cik)]["accessions"].index(acc)
        checks[key] = verify(paths, key, population[which][cik])
    report["raw_review"] = checks
    return report
