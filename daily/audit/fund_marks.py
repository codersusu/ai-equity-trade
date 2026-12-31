"""Recompute the optional one-quarter mark audit. It does not construct an investable universe."""

import argparse
import json

from .currency import FRIDAY, boc
from .mark_extract import parse
from .mark_inputs import DATES, RESULTS, STUDY, american, ewc, main_inputs
from .mark_review import selection, verify
from .mark_statistics import canadian_comparison, fx_check, us_comparison
from .mark_units import ACCN, FUNDS, annual
from .reading_inputs import checked
from .sources import MB, ROOT, digest, filing_index, require

ARCHIVE = "https://www.sec.gov/files/dera/data/form-n-port-data-sets/2020q1_nport.zip"
PROTOCOLS = ("nport_currency", "nport_currency_followup", "nport_balance")


def protocols():
    paths = {name: ROOT / "spec" / (name + ".json") for name in PROTOCOLS}
    require(STUDY["archive"] == ARCHIVE, "archive not pinned")
    for name in PROTOCOLS[1:]:
        item = json.loads(paths[name].read_bytes())
        require(item["follows"] == STUDY["id"], "unknown follow-up")
    require(item["selection"] == sorted(FUNDS), "incorrect schedule cases")
    return {path.name: digest(path) for path in paths.values()}


def allowed(check, reports):
    output = {"bulk": ARCHIVE}
    for a in check:
        url = filing_index(reports[a].cik, a)
        output[a + "_index"] = url
        output[a + "_xml"] = url.rsplit("/", 1)[0] + "/primary_doc.xml"
    idx = filing_index(747546, ACCN)
    output["parn_idx"] = idx
    output["parn_combined"] = idx.rsplit("/", 1)[0] + "/d732372dncsr.htm"
    return output


def audit(meta, fetch=False):
    spec = protocols()
    p, hashes = main_inputs()
    bases = ewc(p["intl_ewc"])
    anchors, last, cl = american(p)
    require(meta["bulk"]["url"] == ARCHIVE, "different quarterly extract")
    bulk = checked(meta["bulk"], 350 * MB, fetch)
    stats, (ca, dual, us), filings = parse(bulk, bases, anchors)
    report, centers = canadian_comparison(ca, bases, filings)
    dual_report, _ = canadian_comparison(dual, bases, filings)
    u, choices = us_comparison(us, cl, filings)
    rate = boc(json.loads(p["boc_cad_week"].read_bytes()))[FRIDAY]
    diagnostic, extra = fx_check(ca, bases, filings, rate)
    check, roles, top = selection(centers, bases, us, choices, cl, filings, extra)
    require(set(FUNDS) <= check.keys(), "annual cases not in XML review")
    require(
        {k: v["url"] for k, v in meta.items()} == allowed(check, filings), "unexpected source list"
    )
    paths = {k: checked(m, 32 * MB, fetch) for k, m in sorted(meta.items()) if k != "bulk"}
    xml, roots = verify(paths, check, filings, ca, us, anchors, cl)
    schedules = annual(paths, roots, filings, cl[DATES[1], "aapl"])
    return {
        "spec_digests": spec,
        "anchor_hashes": hashes,
        "sources": meta,
        "checks": {
            "quarter": stats,
            "canada": report,
            "both_identifiers": dual_report,
            "cad_rate_diagnostic": diagnostic,
            "cad_issue_cases": roles,
            "listing_review_top_three": top,
            "us_reference_sessions": {str(k): str(v) for k, v in last.items()},
            "us": u,
            "source_filings": xml,
            "annual": schedules,
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Fetch missing frozen SEC inputs")
    args = parser.parse_args()
    saved = json.loads(RESULTS.read_bytes())
    require(saved["spec_digests"] == protocols(), "changed protocol")
    require(audit(saved["sources"], args.fetch) == saved, "mark audit differs")
    print("Verified the one-quarter N-PORT extract, original filing cases and annual schedules.")


if __name__ == "__main__":
    main()
