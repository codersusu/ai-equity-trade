"""Reproduce the two-fund comparison across nested filing schedules."""

import argparse
import json

from . import holdings_accounting as acct
from . import holdings_snapshots as snap
from .sources import digest, require


def audit(meta, fetch=False):
    books, annual, shared = snap.inputs(meta, fetch)
    for fund, parser in (("amom", acct.amom), ("mtum", acct.mtum)):
        doc, t = annual[fund]
        data = parser(*acct.tables(doc))
        books[fund]["annual"] = {"accepted_et": t.isoformat(), **data}
    return {
        "spec_sha256": digest(snap.PLAN),
        "sources": meta,
        "primary_sha256": shared,
        "scope": "Two different fiscal years ending in 2021. Normalized equity weights only. A security appearing in a statement is not necessarily a purchase. Annual turnover uses the reported definition, not the weight distance. The conditional denominator envelope is not a reconstruction of monthly values.",
        "funds": books,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="Fetch missing fixed SEC filings only")
    ref = json.loads(snap.REPORT.read_bytes())
    require(
        audit(ref["sources"], parser.parse_args().fetch) == ref,
        "holdings frequency results changed",
    )
    print(
        "Verified two annual filings, 12 original equity sleeves, two corrections and two N-CEN summaries."
    )


if __name__ == "__main__":
    main()
