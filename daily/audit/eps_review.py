"""Recheck selected EPS amounts, headers, dates and disclosure anchors. No price data."""

import argparse
import hashlib
import json
import re
from collections import Counter
from decimal import Decimal as D

from . import eps_frame as frame
from . import eps_originals as original
from .sources import ROOT, digest, require

READINGS = ROOT / "evidence/eps_readings.json"
REPORT = ROOT / "evidence/eps_review.json"
# Only for the inspected statement formats, not an extractor for new filings.
AMOUNTS = re.compile(r"\(\s*\d+\.\d+\s*\)|[−-]?\d+\.\d+|(?<!\w)—(?!\w)")


def parse_cell(s):
    if s == "—":
        return None
    if s.startswith("("):
        return -D(s[1:-1].strip())
    return D(s.replace("−", "-"))


def headers(rows, pos, year):
    first, last, n = pos["quarter_header"], pos["years"], pos["eps"]
    require(0 <= first <= last < n < len(rows), "invalid statement rows")
    require("diluted" in " ".join(rows[max(last, n - 3) : n + 1]).lower(), "missing diluted label")
    region = " ".join(rows[first : last + 1]).lower().replace("\u200b", "")
    quarter = re.search(r"three[- ]month(?:s| period)? ended|thirteen weeks ended", region)
    six = re.search(r"six[- ]month|twenty-six weeks", region)
    require(
        quarter and (not six or quarter.start() < six.start()) and "june" in region, "quarter order"
    )
    labels = [int(y) for y in re.findall(r"\b20\d\d\b", rows[last])]
    require(len(labels) >= 2 and set(labels[:2]) == {year, year - 1}, "two distinct years")
    return labels[:2]


def statement(rows, pos, row):
    year = int(row["filed"][:4])
    labels = headers(rows, pos, year)
    text = rows[pos["eps"]]
    require(hashlib.sha256(text.encode()).hexdigest() == pos["row_digest"], "changed EPS row")
    values = [parse_cell(x) for x in AMOUNTS.findall(text)]
    require(len(values) in {2, 4}, "unexpected value count in " + row["accession"])
    result = {}
    for y, role, metric in ((year, "current", "eps"), (year - 1, "comparative", "comparative_eps")):
        v = values[labels.index(y)]
        read = pos[role]
        require(
            (v is None and read is None) or (v is not None and read is not None and D(read) == v),
            "manual value versus statement",
        )
        result[metric] = (
            "dash"
            if v is None
            else ("agrees" if row[metric] is not None and v == D(row[metric]) else "differs")
        )
    return result


def compare_periods(left, right):
    a = original.interval(left["facts"]["eps"])
    b = original.interval(right["facts"]["comparative_eps"])
    return {
        "earlier_as_reported": list(a) if a else None,
        "later_comparative": list(b) if b else None,
        "result": "unresolved" if not a or not b else "agrees" if a == b else "different",
    }


def review(row, pos, meta, fetch, note):
    require(pos["accession"] == row["accession"], "different case")
    report, path = original.verify(meta, original.label(row), row, fetch)
    flat, rows = original.page_text(path)
    if note:
        for index, anchor in note["anchors"]:
            require(
                index >= 0 and anchor and flat.startswith(anchor, index),
                "disclosure anchor changed",
            )
    report["statement"] = statement(rows, pos, row)
    return report


def summary(checked, pairs, labels):
    def counts(values):
        return dict(sorted(Counter(values).items()))

    def roles(fields):
        return counts(r["roles"][f] for r in checked.values() for f in fields)

    stamps = [r["fsd_minus_index_seconds"] for r in checked.values()]
    return {
        "filings": len(checked),
        "index_available": sum(r["index_available"] for r in checked.values()),
        "packages": sum(r["package_header_stamp"] is not None for r in checked.values()),
        "fsd_minus_edgar_accept_seconds": [min(stamps), max(stamps)],
        "different_to_second": sum(x != 0 for x in stamps),
        "filed_discrepancies": [k for k, r in checked.items() if r["fsd_minus_filed_days"]],
        "eps_xml": roles(("eps", "comparative_eps")),
        "diluted_shares_xml": roles(("shares", "comparative_shares")),
        "eps_statement": counts(s for r in checked.values() for s in r["statement"].values()),
        "quarters": counts(r["result"] for r in pairs.values()),
        "quarter_discrepancies": [k for k, r in pairs.items() if r["result"] != "agrees"],
        "context_labels": counts(labels),
    }


def audit(meta, fetch=False):
    selected = json.loads(frame.REPORT.read_bytes())["selection_for_review"]
    manual = json.loads(READINGS.read_bytes())
    statements = manual["statements"]
    reviews = manual["reviews"]
    sources = {original.label(row) for case in selected.values() for row in case["rows"]}
    require({k.rsplit("_", 1)[0] for k in meta} == sources, "source list mismatch")
    checked, pairs, labels = {}, {}, []
    require(len(reviews) == len(selected) == 14, "case count changed")
    for n, (name, case) in enumerate(sorted(selected.items()), 1):
        key = f"{n:02}"
        note = reviews[key]
        roles = case["rows"]
        require(
            note["group"] == name
            and note["context_document"] == key + ("c" if len(roles) == 3 else "b"),
            "review order changed",
        )
        labels.append(note["label"])
        for j, row in enumerate(roles):
            label = key + "abc"[j]
            checked[label] = review(
                row,
                statements[label],
                meta,
                fetch,
                note if label == note["context_document"] else None,
            )
            if j:
                prior = key + "ab"[j - 1]
                pairs[prior + "_" + label] = compare_periods(checked[prior], checked[label])
    require(set(statements) == set(checked) and len(checked) == 30, "unexpected review list")
    return {
        "screen_sha256": digest(frame.REPORT),
        "readings_sha256": digest(READINGS),
        "sources": meta,
        "scope": "Purposive strata. Manual context notes are not causal labels. A dash is not read as zero. Multiple share counts compatible at reported precision were not collapsed.",
        "exceptions": {
            "09a": "Instance link failed twice (502). Extracted EX-101.INS from the same SEC submission text. Matched primary table rows to the separate document.",
            "10b": "EDGAR filing date differs from the FSD. Checked the full text header without changing either date.",
            "14a": "Index failed (504), including the .htm variant. Used acceptance, report date, primary submission and EX-101.INS only from that accession's full SEC text.",
        },
        "summary": summary(checked, pairs, labels),
        "checks": checked,
        "period_comparisons": pairs,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="Fetch missing original filing objects only"
    )
    ref = json.loads(REPORT.read_bytes())
    require(audit(ref["sources"], parser.parse_args().fetch) == ref, "filing cross-check changed")
    print("Verified 30 quarterly filings, period pairs, statement amounts and context anchors.")


if __name__ == "__main__":
    main()
