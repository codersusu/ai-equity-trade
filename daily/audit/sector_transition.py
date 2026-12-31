"""Replay two historical sector reorganizations, with no price or trading simulation."""

import argparse
import json
import re
from datetime import date
from decimal import Decimal
from xml.etree import ElementTree

import openpyxl
from lxml import html

from . import filings, inventory
from .reading_inputs import checked
from .sector_reports import FUNDS, clean, pairs, schedules
from .sources import CACHE, MB, REFERENCE, ROOT, URLS, digest, filing_index, require

PLAN = ROOT / "spec" / "sector_transition.json"
RULES = ROOT / "spec" / "sector_transition_rows.json"
RESULT = ROOT / "evidence" / "sector_transition.json"
PRIMARY = "spy_distributions"
CIK = 1064641
# Filing date, form, period end if relevant, accession and primary document.
# The same document name can refer to an exhibit index at another accession.
FILINGS = {
    "20151007": ("8-A12B", "", "0001193125-15-339288", "d21711d8a12b.htm"),
    "20151008": ("497", "", "0001193125-15-339505", "d79599d497.htm"),
    "20151027": ("497", "", "0001193125-15-354307", "d79599d497.htm"),
    "20160324": ("497", "", "0001193125-16-516648", "d166737d497.htm"),
    "20160608": ("497", "", "0001193125-16-616678", "d206656d497.htm"),
    "20160629": ("497", "", "0001193125-16-636179", "d206656d497.htm"),
    "20160826": ("N-Q", "2016-06-30", "0001193125-16-694048", "d206626dnq.htm"),
    "20160902": ("497", "", "0001193125-16-699787", "d246445d497.htm"),
    "20160926": ("497", "", "0001193125-16-719418", "d246445d497.htm"),
    "20161014": ("497", "", "0001193125-16-738686", "d270636d497.htm"),
    "20161129": ("25-NSE", "", "0001143362-16-000475", "primary_doc.xml"),
    "20161206": ("N-CSR", "2016-09-30", "0001193125-16-786454", "d235287dncsr.htm"),
    "20180309": ("497", "", "0001193125-18-075424", "d538830d497.htm"),
    "20180618": ("8-A12B", "", "0001193125-18-195371", "d609456d8a12b.htm"),
    "20180619": ("497", "", "0001193125-18-196887", "d578872d497.htm"),
    "20180628": ("497", "", "0001193125-18-207651", "d578872d497.htm"),
    "20180828": ("N-Q", "2018-06-30", "0001193125-18-259922", "d594444dnq.htm"),
    "20180924": ("497", "", "0001193125-18-280145", "d541977d497.htm"),
    "20181004": ("497", "", "0001193125-18-292857", "d541977d497.htm"),
    "20181204": ("N-CSR", "2018-09-30", "0001193125-18-342039", "d623019dncsr.htm"),
}
USAGE = {
    "20151007": "new series registration",
    "20151008": "prospectus",
    "20160324": "additional information",
    "20160608": "preliminary policy change",
    "20160902": "updated policy change",
    "20161014": "redemption notice",
    "20161129": "exchange removal filing",
    "20180309": "additional information",
    "20180618": "new series registration",
    "20180619": "sector changes",
    "20180924": "prospectus",
}
EXHIBITS = {"20151027", "20160629", "20160926", "20180628", "20181004"}


def addresses():
    urls = {}
    for day, (_, _, acc, primary) in FILINGS.items():
        idx = filing_index(CIK, acc)
        urls[day] = idx.rsplit("/", 1)[0] + "/" + primary
        urls[day + "idx"] = idx
    return urls


def inputs(src, fetch=False, cache=CACHE):
    urls = addresses()
    require(
        src.keys() == urls.keys() and all(src[k]["url"] == v for k, v in urls.items()),
        "wrong filing set",
    )
    distributions = json.loads(REFERENCE.read_bytes())["sources"][PRIMARY]
    require(distributions["url"] == URLS[PRIMARY], "wrong historical workbook")
    if fetch:
        inventory.fetch_shared("sector_transition", cache)
    workbook = cache / "objects" / distributions["sha256"]
    require(
        inventory.state(workbook, distributions) == "verified",
        "missing or changed distribution file",
    )
    return (
        distributions["sha256"],
        workbook,
        {k: checked(m, 12 * MB, fetch, cache) for k, m in src.items()},
    )


def documents(files):
    records = {}
    terms = {}
    reports = {}
    for day, (form, period, acc, primary) in FILINGS.items():
        filed = date.fromisoformat(day)
        index = files[day + "idx"]
        at = filings.accepted(index, acc)
        content = clean(html.fromstring(index.read_bytes()).text_content())
        require(
            f"{CIK:010}" in content
            and f"Form {form} -" in content
            and f"Filing Date {filed}" in content
            and f"{primary} {form}" in content
            and 0 <= (filed - at.date()).days <= 3
            and (not period or f"Period of Report {period}" in content),
            f"wrong index: {day}",
        )
        raw = files[day].read_bytes()
        if form == "25-NSE":
            root = ElementTree.fromstring(raw)
            require(
                root.findtext("issuer/cik") == str(CIK)
                and root.findtext("descriptionClassSecurity")
                == "The Financial Services Select Sector SPDR Fund"
                and root.findtext("signatureData/signatureDate") == str(filed),
                "removal document",
            )
        else:
            page = html.fromstring(raw, parser=html.HTMLParser(no_network=True))
            text = clean(page.text_content())
            require(
                text.startswith(f"{form} 1 {primary} ")
                and "select sector spdr trust" in text.casefold(),
                f"wrong filing: {day}",
            )
            if period:
                end = date.fromisoformat(period)
                books = schedules(page, end)
                for name, ticker in FUNDS.items():
                    if ticker in books:
                        require(
                            re.search(
                                rf"the {name} select sector spdr fund \(?{ticker.lower()}\b",
                                text.casefold(),
                            ),
                            "missing historical name and ticker",
                        )
                exact = pairs(books, end.year)
                sensitivity = pairs(books, end.year, loose=True)
                reports[period] = {
                    "lag_calendar_days": (filed - end).days,
                    "full_name": exact,
                    "without_punctuation": sensitivity if exact != sensitivity else "same metrics",
                }
            if day in EXHIBITS:
                require("exhibit index" in text.casefold() and len(text) < 1000, "inspect exhibit")
            else:
                terms[day] = text
        records[day] = {
            "filed": str(filed),
            "accepted_et": at.isoformat(),
            "accession": acc,
            "form": form,
            "report": period or None,
            "use": "schedule"
            if period
            else ("exhibit index only" if day in EXHIBITS else USAGE[day]),
        }
    return records, reports, terms


def events(terms):
    checks = {
        "20151007": (
            "Financial Services Select Sector SPDR Fund NYSE Arca",
            "Real Estate Select Sector SPDR Fund NYSE Arca",
        ),
        "20151008": ("(XLFS)", "(XLRE)"),
        "20160324": ("STATEMENT OF ADDITIONAL INFORMATION",),
        "20160608": ("mid-September 2016", "transfer Real Estate Stocks"),
        "20160902": (
            "close of business on September 16, 2016",
            "in-kind distribution of the XLRE shares",
        ),
        "20161014": (
            "November 14, 2016 will be the last day of trading",
            "on or about November 22",
        ),
        "20161206": (
            "Financial Services Select Sector SPDR Fund*",
            "Real Estate Select Sector SPDR Fund*",
            "Each Fund was formed on October 7, 2015 and commenced operations on October 8, 2015",
            "halted prior to market open on November 15, 2016",
            "Proceeds of the redemption were sent to shareholders on or about November 21, 2016",
        ),
        "20180309": ("STATEMENT OF ADDITIONAL INFORMATION",),
        "20180618": ("Communication Services Select Sector SPDR Fund NYSE Arca",),
        "20180619": (
            "As of June 18, 2018",
            "after the close of business on September 21, 2018",
            "either Consumer Discretionary or Information Technology",
        ),
        "20180924": ("(XLC)",),
        "20181204": (
            "The Communication Services Select Sector SPDR Fund was formed on June 18, 2018 and commenced operations on June 19, 2018",
        ),
    }
    for k, phrases in checks.items():
        require(all(p.casefold() in terms[k].casefold() for p in phrases), f"inspect terms: {k}")
    return {
        "XLFS_and_XLRE": {"formed": "2015-10-07", "operations": "2015-10-08"},
        "XLFS_exit": {
            "announced_last_trading_day": "2016-11-14",
            "halt_before_open": "2016-11-15",
            "approximate_cash_date_in_notice": "2016-11-22",
            "approximate_sent_date_in_report": "2016-11-21",
            "exchange_filing": "2016-11-29",
        },
        "XLC": {
            "formed": "2018-06-18",
            "operations": "2018-06-19",
            "announced_change_after_close": "2018-09-21",
        },
    }


def entitlement(annual, rows):
    match = re.findall(
        r"on September 16, 2016, XLF declared a special dividend to its shareholders\. "
        r"Shareholders of record on September 21, 2016 \(Record Date\) received a distribution of shares of XLRE\. "
        r"For each share of XLF held, an eligible shareholder received (0\.\d+) shares of XLRE\. "
        r"The special dividend was paid on September 22, 2016\.",
        annual,
    )
    require(len(match) == 1, "unknown or ambiguous special dividend")
    ratio = Decimal(match[0])
    header = next(rows)
    require(
        tuple(header[1:7])
        == ("TICKER", "CUSIP", "EX-DATE", "RECORD DATE", "PAYABLE DATE", "DIVIDEND ($)"),
        "distribution columns",
    )
    results = [r for r in rows if r[1] == "XLF" and tuple(r[4:6]) == ("09/21/2016", "09/22/2016")]
    require(
        len(results) == 1 and results[0][3] == "09/19/2016", "missing or ambiguous distribution"
    )
    units = {}
    for n in (1, 10, 100):
        qty = n * ratio
        units[str(n)] = {
            "entitlement": str(qty),
            "integer_part": int(qty),
            "fraction": str(qty - int(qty)),
        }
    workbook_value = Decimal(str(results[0][6]))
    return {
        "declared": "2016-09-16",
        "ex_in_workbook": "2016-09-19",
        "record": "2016-09-21",
        "paid_by_fund": "2016-09-22",
        "XLRE_per_XLF": str(ratio),
        "workbook_column": header[6],
        "same_numeral": ratio == workbook_value,
        "theoretical_units": units,
        "broker_receipt": None,
        "fractional_processing": None,
        "spendable_cash": None,
    }


def audit(src, fetch=False, cache=CACHE):
    sha, workbook, files = inputs(src, fetch, cache)
    records, books, terms = documents(files)
    with workbook.open("rb") as f:
        wb = openpyxl.load_workbook(f, read_only=True, data_only=True)
        try:
            event = entitlement(terms["20161206"], wb["dividend"].iter_rows(values_only=True))
        finally:
            wb.close()
    return {
        "spec_sha256": digest(PLAN),
        "rules_sha256": digest(RULES),
        "primary_sha256": {PRIMARY: sha},
        "sources": src,
        "filings": records,
        "schedules": books,
        "events": events(terms),
        "in_kind": event,
        "scope": "Four historical common-stock books. No between-date holdings, prices, executions, broker receipts or returns inferred.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="retrieve missing public files")
    args = parser.parse_args()
    saved = json.loads(RESULT.read_bytes())
    require(saved == audit(saved["sources"], args.fetch), "sector transition audit differs")
    print("Verified 20 filings, 44 common-stock schedules and XLF distribution units.")


if __name__ == "__main__":
    main()
