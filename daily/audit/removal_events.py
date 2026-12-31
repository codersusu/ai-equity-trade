"""Read the nearest 8-K without using MIDAS or treating every report as an exit alert.

These are manually inspected anchors in the primary report. No claim is made
about other documents, the first warning, or a request becoming effective.
"""

import json
import re
from datetime import date
from typing import NamedTuple

from lxml import html

from . import removal_reports as rr
from .sources import CACHE, require

MONTH = {10: "October", 11: "November", 12: "December"}


class Report(NamedTuple):
    subject: str
    phrase: str
    completed_or_effective: str | None = None
    status: str | None = None
    status_phrase: str | None = None
    trading_boundary: str | None = None


# Dates refer to the events described by the primary report, not SEC receipt.
# Use "request" when the issuer only described an instruction to the venue.
MANUAL = {
    "01": Report("pending", "closing of the merger will occur on or about November 22, 2019"),
    "04": Report("earnings", "announcing its earnings for the quarter"),
    "05": Report("forbearance", "Amendment to the Term Loan Forbearance Agreement"),
    "06": Report(
        "completed",
        "WSP Global completed the previously announced acquisition",
        "2019-12-31",
        "request_after_close",
        "suspended immediately following the close of trading on December 31",
        "2019-12-31",
    ),
    "07": Report(
        "completed",
        "November 21, 2019, the Merger was completed",
        "2019-11-21",
        "reported_before_open",
        "was suspended prior to the opening of the NYSE on November 21",
        "2019-11-21",
    ),
    "10": Report(
        "completed",
        "effective time of the Merger on November 8",
        "2019-11-08",
        "reported_before_open",
        "ceased trading on Nasdaq prior to market open on November 8",
        "2019-11-08",
    ),
    "11": Report(
        "completed",
        "Rudolph and Nanometrics completed their previously announced Merger",
        "2019-10-25",
        "request_before_open",
        "suspended prior to market open on October 28",
        "2019-10-28",
    ),
    "12": Report(
        "completed",
        "October 29, 2019, SMS USA completed the acquisition",
        "2019-10-29",
        "request_no_boundary",
        "requested that NYSE American suspend trading",
    ),
    "13": Report(
        "completed",
        "Merger became effective on October 21",
        "2019-10-21",
        "already_halted_future_suspension",
        "halted and will be suspended prior to the open of trading on October 22",
        "2019-10-22",
    ),
    "14": Report("incentive_plan_and_charter", "adopted the 2019 Long Term Incentive Plan"),
    "15": Report(
        "completed",
        "Parent completed its acquisition of the Company",
        "2019-12-04",
        "reported_before_open",
        "was suspended prior to the opening of the NYSE on December 4",
        "2019-12-04",
    ),
    # The after-close language attaches directly to withdrawal of the listing.
    "16": Report(
        "completed",
        "effective as of December 6, 2019",
        "2019-12-06",
        "request_no_boundary",
        "requested that the NYSE (i) suspend trading of SunTrust Common Stock",
    ),
    "17": Report("merger_vote", "approved the Agreement and Plan of Merger"),
    "18": Report(
        "completed",
        "consummation, on December 19, 2019",
        "2019-12-19",
        "reported_after_close",
        "was suspended after the close of trading on NASDAQ on December 18",
        "2019-12-18",
    ),
    "20": Report(
        "completed",
        "following consummation of the Offer, Merger Sub merged",
        "2019-12-17",
        "request_before_open",
        "halt trading in the Shares on December 17, 2019, prior to market open",
        "2019-12-17",
    ),
    "23": Report(
        "completed",
        "effective on November 1, 2019",
        "2019-11-01",
        "request_before_open",
        "prior to the opening of the market on November 1, 2019",
        "2019-11-01",
    ),
    "24": Report(
        "completed",
        "Merger Sub merged with and into G&W",
        "2019-12-30",
        "reported_before_open",
        "was suspended prior to the opening of the NYSE on the Closing Date",
        "2019-12-30",
    ),
}


def verify_report(key, symbol, s, items):
    r = MANUAL[key]
    require(r.phrase in s and items, "primary report not matched: " + key)
    if symbol:
        require(
            re.search(r"\bcommon\b.{1,55}?\b" + re.escape(symbol) + r"\b", s[:2380], re.IGNORECASE),
            "cover mismatch in 8-K: " + key,
        )
    require(
        ("3.01" in items) == ("2.01" in items) == (r.subject == "completed"),
        "revisit primary report items: " + key,
    )
    for value in (r.completed_or_effective, r.trading_boundary):
        if value:
            dt = date.fromisoformat(value)
            require(
                f"{MONTH[dt.month]} {dt.day}, {dt.year}" in s[1900:], "event date changed: " + key
            )
    if r.status:
        require(r.status_phrase in s and r.completed_or_effective, "trading language: " + key)
    return {
        "subject": r.subject,
        "index_items": items,
        "cover_matches_prior_code": True if symbol else None,
        "completed_or_effective": r.completed_or_effective,
        "status": r.status,
        "trading_boundary": r.trading_boundary,
    }


def classify(links, events):
    files = json.loads(rr.MAP.read_bytes())["sources"]
    require(events.keys() == MANUAL.keys(), "event sample changed")
    out = {}
    for k, path in events.items():
        link = links[k]
        meta = files[link["event"]["acc"] + "_idx"]
        doc = html.fromstring(
            (CACHE / "objects" / meta["sha256"]).read_bytes(),
            parser=html.HTMLParser(no_network=True),
        )
        items = re.findall(r"Item\s+(\d+\.\d+)", rr.fact_text(doc))
        out[k] = verify_report(k, link["symbol"], rr.fact_text(rr.body(path)), items)
    return out
