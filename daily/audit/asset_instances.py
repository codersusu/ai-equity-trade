"""Trace selected rounded labels to exact instants, without matching on date alone."""

import re
from datetime import date
from decimal import Decimal as D

from lxml import etree

from . import eps_originals as orig
from . import reading_crosscheck as cr
from .asset_frame import ASSETS, LEASE, TAGS
from .sources import require


def in_label(d, year):
    """For the December month end, adjacent month ends are exactly 31 days away."""
    return abs((d - date(year, 12, 31)).days) <= 15


def metadata(root, cs, cik):
    def value(label):
        values = set()
        for x in root.findall("{*}" + label):
            if not re.fullmatch(
                r"https?://xbrl.sec.gov/dei/" + orig.NS_VERSION, etree.QName(x).namespace or ""
            ):
                continue
            c = cs[x.get("contextRef")]
            if cr.issuer(c) == cik and not cr.separate(c):
                values.add((x.text or "").strip())
        require(len(values) == 1, "missing or nonunique DEI " + label)
        return values.pop()

    require(int(value("EntityCentralIndexKey")) == cik, "wrong issuer")
    require(value("DocumentType") == "10-K", "not a 10-K")
    # Keep conflicts such as FY in SUB versus Q4 in the issuer's DEI.
    return date.fromisoformat(value("DocumentPeriodEndDate")), value("DocumentFiscalPeriodFocus")


def extract(path, cik, year, target):
    parser = etree.XMLParser(no_network=True, resolve_entities=False)
    tree = (
        etree.fromstring(path, parser).getroottree()
        if isinstance(path, bytes)
        else etree.parse(str(path), parser)
    )
    root = tree.getroot()
    require(root.tag == cr.X + "xbrl" and not tree.docinfo.doctype, "unexpected filing XML")
    cs = cr.elements(root, "context")
    units = cr.elements(root, "unit")
    end, focus = metadata(root, cs, cik)
    require(end == target and in_label(end, year), "annual period differs")
    output = {p + tag: set() for tag in TAGS for p in ("", "prior_")}
    for tag in TAGS:
        for x in root.findall("{*}" + tag):
            if not re.fullmatch(
                r"https?://fasb.org/us-gaap/" + orig.NS_VERSION, etree.QName(x).namespace or ""
            ):
                continue
            c = cs[x.get("contextRef")]
            if cr.issuer(c) != cik or cr.separate(c) or not (x.text or "").strip():
                continue
            unit = units[x.get("unitRef")]
            if len(unit) != 1 or unit[0].tag != cr.X + "measure" or cr.measure(unit[0]) != cr.USD:
                continue
            stamp = c.findtext(cr.X + "period/" + cr.X + "instant")
            require(stamp is not None, "non-instant asset amount")
            d = date.fromisoformat(stamp)
            value = D(x.text.strip())
            require(value.is_finite(), "non-finite asset amount")
            for p, y in (("", year), ("prior_", year - 1)):
                if in_label(d, y):
                    output[p + tag].add((d, value))
    return focus, {f: sorted(z) for f, z in output.items()}


def matched_dates(value, rows):
    if value is None:
        return []
    return sorted({d for d, v in rows if v == D(value)})


def classify(amount, dates, base):
    if amount is None:
        return "not_in_fsd"
    if not dates:
        return "no_amount_match"
    if len(dates) != 1:
        return "multiple_dates"
    if len(base) != 1:
        return "no_unique_asset_date"
    days = (dates[0] - base[0]).days
    return "same" if days == 0 else "next_day" if days == 1 else "other"


def sign(n):
    return "up" if n > 0 else "down" if n < 0 else "flat"


def trace(amounts, facts, target):
    require(set(amounts) == set(facts), "fields changed")
    dates = {k: matched_dates(amounts[k], facts[k]) for k in amounts}
    same_end = dates[ASSETS] == [target]
    labels = {}
    for p, label in (("", "current"), ("prior_", "previous")):
        total, line = p + ASSETS, p + LEASE
        labels[label] = {
            "asset_dates": [str(d) for d in dates[total]],
            "lease_dates": [str(d) for d in dates[line]],
            "lease_status": classify(amounts[line], dates[line], dates[total]),
            "nonblank_lease_dates_in_xml": sorted({str(d) for d, _ in facts[line]}),
            "asset_candidates": len(facts[total]),
            "lease_candidates": len(facts[line]),
        }
    valid = all(
        amounts[p + LEASE] is not None and 0 <= D(amounts[p + LEASE]) < D(amounts[p + ASSETS])
        for p in ("", "prior_")
    )
    joint = same_end and all(labels[l]["lease_status"] == "same" for l in labels)
    signs = None
    if valid and joint:
        a, b, u, v = (D(amounts[k]) for k in (ASSETS, "prior_" + ASSETS, LEASE, "prior_" + LEASE))
        signs = {"with": sign(a - b), "without": sign((a - u) - (b - v))}
    return {
        **labels,
        "closing_total_matches_cover": same_end,
        "both_lines_valid_by_amount": valid,
        "both_lines_and_dates_usable": signs is not None,
        "paired_direction": signs,
    }
