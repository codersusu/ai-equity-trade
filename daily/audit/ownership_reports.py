"""Cross-check selected public Form 4 submissions, retaining no personal text in results."""

import re
from collections import Counter
from datetime import datetime, time
from decimal import ROUND_HALF_UP, Decimal

from lxml import etree

from .calendars import NY
from .ownership_frame import normalize, stage, stamp, terms
from .sources import require


def submitted(raw, acc):
    """Extract acceptance and filing date independently of the bulk format."""
    header = raw.partition(b"<DOCUMENT>")[0]

    def field(name, pattern):
        values = re.findall(name + rb"\s*(" + pattern + rb")\s*(?:\r?\n|$)", header)
        require(len(values) == 1, "missing header field")
        return values[0].decode("ascii")

    require(field(rb"ACCESSION NUMBER:", rb"[0-9-]+") == acc, "wrong accession")
    require(field(rb"CONFORMED SUBMISSION TYPE:", rb"\S+") == "4", "wrong form")
    at = datetime.strptime(field(rb"<ACCEPTANCE-DATETIME>", rb"\d{14}"), "%Y%m%d%H%M%S").replace(
        tzinfo=NY
    )
    day = datetime.strptime(field(rb"FILED AS OF DATE:", rb"\d{8}"), "%Y%m%d").date()
    # Ignore every later file, signature and attachment.
    first = raw.split(b"<DOCUMENT>", 1)[-1].partition(b"</DOCUMENT>")[0]
    xml = first.partition(b"<XML>")[2].partition(b"</XML>")[0].strip()
    require(xml and b"<!DOCTYPE" not in xml, "missing or unexpected XML")
    root = etree.fromstring(
        xml, parser=etree.XMLParser(load_dtd=False, no_network=True, resolve_entities=False)
    )
    require(
        root.tag == "ownershipDocument" and root.findtext("documentType") == "4",
        "wrong primary document",
    )
    return at, day, root


def flag(s):
    require(s in ("", "0", "false", "1", "true"), "unexpected role flag")
    return s in ("1", "true")


def owner_roles(root):
    found = []
    for person in root.findall("reportingOwner"):
        tags = ["Director", "Officer", "TenPercentOwner", "Other"]
        roles = [
            r
            for r in tags
            if flag(person.findtext("reportingOwnerRelationship/is" + r, "").strip())
        ]
        who = int(person.findtext("reportingOwnerId/rptOwnerCik"))
        found.append((who, "".join(roles)))
    return sorted(found)


def raw_lines(root):
    result = []
    for tr in root.findall("nonDerivativeTable/nonDerivativeTransaction"):

        def get(s, element=tr):
            return element.findtext(s, "").strip()

        result.append(
            {
                "TRANS_FORM_TYPE": get("transactionCoding/transactionFormType"),
                "TRANS_CODE": get("transactionCoding/transactionCode"),
                "TRANS_ACQUIRED_DISP_CD": get(
                    "transactionAmounts/transactionAcquiredDisposedCode/value"
                ),
                "DIRECT_INDIRECT_OWNERSHIP": get("ownershipNature/directOrIndirectOwnership/value"),
                "TRANS_SHARES": get("transactionAmounts/transactionShares/value"),
                "TRANS_PRICEPERSHARE": get("transactionAmounts/transactionPricePerShare/value"),
                "EQUITY_SWAP_INVOLVED": get("transactionCoding/equitySwapInvolved"),
                "SECURITY_TITLE": get("securityTitle/value"),
                "TRANS_DATE": get("transactionDate/value"),
                "note_ids": {el.get("id") for el in tr.iter("footnoteId")},
            }
        )
    return result


def line_key(row, rounded=False):
    d = row["TRANS_DATE"]

    def num(value):
        if not value:
            return None
        x = Decimal(value)
        require(x.is_finite(), "malformed filed number")
        return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if rounded else x

    return (
        datetime.strptime(d, "%Y-%m-%d").date() if len(d) == 10 and d[4] == "-" else stamp(d),
        normalize(row["SECURITY_TITLE"]),
        row["TRANS_FORM_TYPE"],
        row["TRANS_CODE"],
        row["TRANS_ACQUIRED_DISP_CD"],
        row["DIRECT_INDIRECT_OWNERSHIP"],
        flag(row["EQUITY_SWAP_INVOLVED"]),
        num(row["TRANS_SHARES"]),
        num(row["TRANS_PRICEPERSHARE"]),
    )


def compare_rows(bulk, xml, rounded=False):
    return Counter(line_key(x, rounded) for x in bulk) == Counter(line_key(x, rounded) for x in xml)


def projection(rows, index):
    """Post-inspection isolation of quantity (7) or price (8) precision, as multisets."""
    require(index in {7, 8}, "unexpected projection")
    return Counter(t[:7] + (t[index],) for t in map(line_key, rows))


def note_map(root):
    notes = {}
    for el in root.findall("footnotes/footnote"):
        k = el.get("id")
        require(k and k not in notes, "missing or duplicate note identifier")
        notes[k] = normalize("".join(el.itertext()))
    if r := root.findtext("remarks", "").strip():
        notes["remarks"] = normalize(r)
    return notes


def crosscheck(raw, original, people, bulk_lines, bulk_hits, calendar):
    accession = original["ACCESSION_NUMBER"]
    at, day, root = submitted(raw, accession)
    issuer = int(root.findtext("issuer/issuerCik"))
    who = owner_roles(root)
    trades = raw_lines(root)
    eligible = [r for r in trades if stage(r, who) == 6]
    refs = set().union(*(row["note_ids"] for row in eligible))
    notes = note_map(root)
    flags = terms(notes.values())
    listed = sorted((c, s.replace(",", "")) for c, s in people)
    selected_bulk = [r for r in bulk_lines if stage(r, people) == 6]
    fields = {
        "same_issuer": issuer == int(original["ISSUERCIK"]),
        "same_filing_day": day == stamp(original["FILING_DATE"]),
        "same_owner_count": len(who) == len(people),
        "same_owner_roles": who == listed,
        "table_i_match": compare_rows(bulk_lines, trades),
        "table_i_match_two_decimals": compare_rows(bulk_lines, trades, True),
        "eligible_match": compare_rows(selected_bulk, eligible),
        "eligible_match_two_decimals": compare_rows(selected_bulk, eligible, True),
        "post_selected_share_match": projection(selected_bulk, 7) == projection(eligible, 7),
        "post_selected_price_match": projection(selected_bulk, 8) == projection(eligible, 8),
        "same_report_markers": flags == bulk_hits,
        "all_linked_notes_found": refs <= notes.keys(),
    }
    clock = {
        "accepted_et": at.isoformat(),
        "same_acceptance_date": at.date() == day,
        "after_scheduled_close": at > calendar[day][1],
        "after_1730": at > datetime.combine(day, time(17, 30), NY),
        "after_2200": at > datetime.combine(day, time(22), NY),
        "after_2330": at > datetime.combine(day, time(23, 30), NY),
    }
    return fields, clock, flags, refs, notes
