"""Trace selected annual figures to balance-sheet and lease dates in the filed instances."""

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import datetime

from . import asset_cases as ac
from . import asset_frame as af
from . import asset_instances as xi
from . import eps_originals as orig
from . import filings, removal_inputs
from .sources import MB, digest, filing_index, require


def key(acc, cik):
    require(
        type(cik) is int
        and 0 < cik < 10**10
        and re.fullmatch(r"\d{10}-\d{2}-\d{6}", acc, re.ASCII),
        "invalid SEC identifier",
    )
    return "ag_" + acc.replace("-", "")


def locate(path, note):
    """Check exact text windows underlying human reading, not automatic interpretation."""
    s, _ = orig.page_text(path)
    require(note["reading"] and note["windows"], "source reading missing")
    for start, length, sha in note["windows"]:
        require(
            start >= 0 and 0 < length <= 750 and start + length <= len(s), "invalid text window"
        )
        block = s[start : start + length]
        require(hashlib.sha256(block.encode()).hexdigest() == sha, "disclosure moved or changed")


def review(acc, r, source, note):
    cik = r["cik"]
    label = key(acc, cik)
    url = filing_index(cik, acc)
    idx = source.file(label + "_idx", url, 2 * MB)
    target = filings.index_date(idx, acc, "Period of Report")
    filed = filings.index_date(idx, acc, "Filing Date")
    accepted = filings.accepted(idx, acc)
    require(filed >= target, "wrong chronology")
    path = source.file(label + "_xml", orig.cr.instance_url(idx, cik, acc), 24 * MB)
    focus, facts = xi.extract(path, cik, r["year"], target)
    traced = xi.trace(r["amounts"], facts, target)
    if r["document"]:
        doc = source.file(label + "_doc", removal_inputs.primary(idx, url), 35 * MB)
        locate(doc, note)
    return {
        "sample": r["sample"],
        "group": r["group"],
        "selection_sha256": r["digest"],
        "source_key": label,
        "fiscal_label": r["year"],
        "cik": cik,
        "amounts": r["amounts"],
        "issuer_period_focus": focus,
        "period_end": str(target),
        "filed": str(filed),
        "accepted_et": accepted.isoformat(),
        "fsd_accepted": r["accepted"],
        "fsd_minus_index_seconds": int(
            (datetime.fromisoformat(r["accepted"]) - accepted.replace(tzinfo=None)).total_seconds()
        ),
        "primary_reviewed": r["document"],
        **traced,
    }


def counts(rows):
    joint = [v["paired_direction"] for v in rows if v["paired_direction"] is not None]
    return {
        "filings": len(rows),
        "reviewed_primary": sum(r["primary_reviewed"] for r in rows),
        "acceptance_difference": sum(r["fsd_minus_index_seconds"] != 0 for r in rows),
        "issuer_period_focus": dict(Counter(r["issuer_period_focus"] for r in rows)),
        "closing_total_matches_cover": sum(r["closing_total_matches_cover"] for r in rows),
        "two_distinct_unique_totals": sum(
            len(r["current"]["asset_dates"]) == len(r["previous"]["asset_dates"]) == 1
            and r["current"]["asset_dates"] != r["previous"]["asset_dates"]
            for r in rows
        ),
        "both_lines_valid_by_amount": sum(r["both_lines_valid_by_amount"] for r in rows),
        "both_lines_and_dates_usable": len(joint),
        "up_to_down": sum(x["with"] == "up" and x["without"] == "down" for x in joint),
        "down_to_up": sum(x["with"] == "down" and x["without"] == "up" for x in joint),
        "tie_changed": sum((x["with"] == "flat") != (x["without"] == "flat") for x in joint),
        **{
            l: {
                "lease_dates_vs_assets": dict(Counter(r[l]["lease_status"] for r in rows)),
                "not_in_fsd_but_xml_line": sum(
                    r[l]["lease_status"] == "not_in_fsd"
                    and bool(r[l]["nonblank_lease_dates_in_xml"])
                    for r in rows
                ),
            }
            for l in ("current", "previous")
        },
    }


def audit(meta, fetch=False):
    shared, sizes, picks, extra = ac.sample(fetch)
    notes = json.loads(ac.READINGS.read_bytes())
    require(
        notes.keys() == {a for a, r in picks.items() if r["document"]}, "narrative sample changed"
    )
    source = removal_inputs.Sources(meta, fetch)
    observations = {acc: review(acc, r, source, notes.get(acc)) for acc, r in picks.items()}
    require(source.used.keys() == meta.keys(), "unused source")
    groups = {r["group"] for r in observations.values()}
    rows = list(observations.values())
    return {
        "scope_sha256": digest(ac.PLAN),
        "readings_sha256": digest(ac.READINGS),
        "original_report_sha256": digest(af.REPORT),
        "primary_sha256": shared,
        "sources": meta,
        "additional_frame": sizes,
        "exploratory_2019_split_after_date_check": extra,
        "caution": "Deliberately stratified source review. Exact dates are necessary but do not establish equal accounting treatment. A zero is a numerical label, not evidence that no lease existed. Do not extrapolate.",
        "summary": counts(rows),
        "strata": {g: counts([v for v in rows if v["group"] == g]) for g in sorted(groups)},
        "observations": observations,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Fetch missing registered SEC sources")
    saved = json.loads(ac.REPORT.read_bytes())
    require(
        audit(saved["sources"], parser.parse_args().fetch) == saved, "annual filing dates changed"
    )
    print("Verified exact XBRL instants, annual covers and targeted disclosure references.")


if __name__ == "__main__":
    main()
