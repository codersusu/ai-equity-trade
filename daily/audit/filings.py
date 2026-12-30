"""Audit a quarter of filing metadata and a few issuer-specific edge cases."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter
from datetime import date, datetime
from io import TextIOWrapper
from math import ceil
from pathlib import Path
from statistics import median
from xml.etree import ElementTree
from zipfile import ZipFile
from zoneinfo import ZoneInfo

from lxml import html

from .sources import MB, MS_10K, QUARTER_CHECKS, require

NY = ZoneInfo("America/New_York")
FORMS = ("10-K", "10-Q", "10-K/A", "10-Q/A")


def read_member(path, member, max_bytes):
    """Read exactly one bounded member. In particular do not unpack num.txt."""
    with ZipFile(path) as z:
        require(z.namelist().count(member) == 1, f"missing/duplicate {member}")
        require(z.getinfo(member).file_size <= max_bytes, f"{member} too large")
        with z.open(member) as f:
            yield from TextIOWrapper(f, encoding="latin-1", newline="")


def accepted(doc: Path, accession: str) -> datetime:
    page = html.fromstring(doc.read_bytes())
    require(accession in page.text_content(), "unexpected EDGAR accession")
    values = page.xpath('//*[normalize-space(text())="Accepted"]/following-sibling::*[1]/text()')
    require(len(values) == 1, "missing or ambiguous EDGAR acceptance time")
    return datetime.strptime(values[0].strip(), "%Y-%m-%d %H:%M:%S").replace(tzinfo=NY)


def ms_versions(paths):
    data = json.loads(paths["ms_facts"].read_bytes())
    require(
        (data["cik"], data["taxonomy"], data["tag"]) == (789019, "us-gaap", "NetIncomeLoss"),
        "wrong company or concept",
    )
    records = {}
    for item in data["units"]["USD"]:
        if (
            item["form"] != "10-K"
            or item.get("start") != "2015-07-01"
            or item["end"] != "2016-06-30"
            or item["accn"] not in MS_10K
        ):
            continue
        require(item["accn"] not in records, "ambiguous MSFT fact")
        records[item["accn"]] = item
    require(set(records) == set(MS_10K), "expected three MSFT versions")
    output = []
    for year, accession in enumerate(MS_10K, 2016):
        fact = records[accession]
        ts = accepted(paths[f"ms_fy{year}"], accession)
        require(fact["filed"] == ts.date().isoformat(), "MSFT filing/index disagreement")
        output.append(
            {"accession": accession, "accepted_et": ts.isoformat(), "net_income_usd": fact["val"]}
        )
    return output


def parse_master(lines, forms=FORMS):
    master = {form: {} for form in forms}
    total = 0
    for row in lines:
        if not row[:1].isdigit():
            continue
        cik, _, form, filed, filename = row.strip().split("|")
        total += 1
        if form not in master:
            continue
        number = filename.split("/")[-1].removesuffix(".txt")
        require(re.fullmatch(r"\d{10}-\d{2}-\d{6}", number), "malformed accession")
        # Multiple co-registrants can share an accession (e.g. joint 10-K).
        issuers = master[form].setdefault(number, set())
        require(
            all(c != int(cik) and dt == date.fromisoformat(filed) for c, dt in issuers),
            "duplicate CIK or conflicting dates for a filing",
        )
        issuers.add((int(cik), date.fromisoformat(filed)))
    return master, total


def rounded_period_note(path):
    """FSD labels are coarse. Confirm the specification included in this archive."""
    raw = "".join(read_member(path, "readme.htm", 2 * MB))
    page = html.fromstring(raw, parser=html.HTMLParser(no_network=True))
    text = " ".join(page.text_content().split())
    for clause in (
        "period Balance Sheet Date, rounded to nearest month-end.",
        "ddate The end date for the data value, rounded to the nearest month end.",
        "qtrs The count of the number of quarters represented by the data value, rounded to the nearest whole number.",
    ):
        require(clause in text, "unexpected FSD temporal precision")
    return {"period": "nearest_month_end", "ddate": "nearest_month_end", "qtrs": "nearest_integer"}


def index_date(path: Path, accession: str, label: str) -> date:
    require(label in {"Filing Date", "Period of Report"}, "unexpected index label")
    doc = html.fromstring(path.read_bytes(), parser=html.HTMLParser(no_network=True))
    require(accession in doc.text_content(), "unexpected EDGAR accession")
    dates = doc.xpath("//*[normalize-space(text())=$key]/following-sibling::*[1]/text()", key=label)
    require(len(dates) == 1, "missing or ambiguous EDGAR date")
    return date.fromisoformat(dates[0].strip())


def coverage(master, sub):
    """Denominator is filings, not listed stocks. Keep the two sets separate."""
    coverage_by_form = {}
    for form in FORMS:
        members = master[form]
        rows = [r for r in sub if r["form"] == form]
        if not members and not rows:
            continue
        accs = {r["adsh"] for r in rows}
        require(len(accs) == len(rows), f"{form}: duplicate accession in FSD")
        times = Counter()
        lags = []
        for r in rows:
            filed = date.fromisoformat(r["filed"])
            if r["adsh"] in members:
                require((int(r["cik"]), filed) in members[r["adsh"]], "CIK/filing mismatch")
            ts = datetime.fromisoformat(r["accepted"])
            times["accepted_at_or_after_1600"] += int(ts.hour >= 16)
            times["filed_date_not_acceptance_day"] += int(ts.date() != filed)
            if r["period"]:
                lags.append((filed - date.fromisoformat(r["period"])).days)
        lags.sort()
        coverage_by_form[form] = {
            "master_rows": sum(map(len, members.values())),
            "master_joint_filings": sum(len(ids) > 1 for ids in members.values()),
            "master_filings": len(members),
            "fsd": len(rows),
            "matched": len(accs & members.keys()),
            "master_only": len(members.keys() - accs),
            "fsd_only": len(accs - members.keys()),
            **times,
            "rounded_periods": len(lags),
            "rounded_period_to_filed_median_days": median(lags) if lags else None,
            "rounded_period_to_filed_p90_days": lags[ceil(0.9 * len(lags)) - 1] if lags else None,
        }
    return coverage_by_form


def quarter(paths):
    master, total = parse_master(read_member(paths["edgar_master"], "master.idx", 45 * MB))
    lines = read_member(paths["edgar_fsd"], "sub.txt", 5 * MB)
    sub = list(csv.DictReader(lines, delimiter="\t", quoting=csv.QUOTE_NONE))
    require(sub and all("20190101" <= r["filed"] <= "20190331" for r in sub), "wrong quarter")
    by_acc = {r["adsh"]: r for r in sub}
    require(len(by_acc) == len(sub), "non-unique FSD records")
    probes = {}
    for name, (cik, accession) in QUARTER_CHECKS.items():
        row = by_acc[accession]
        ts = accepted(paths[f"{name}_q"], accession)
        require(int(row["cik"]) == cik and row["form"] == "10-Q", "wrong filing")
        # FSD supplies a naive clock field. Compare wall times, not instants.
        fsd = datetime.fromisoformat(row["accepted"])
        delta = fsd - ts.replace(tzinfo=None)
        end = index_date(paths[f"{name}_q"], accession, "Period of Report")
        filed = index_date(paths[f"{name}_q"], accession, "Filing Date")
        require(date.fromisoformat(row["filed"]) == filed, "filing date conflict")
        rounded = date.fromisoformat(row["period"])
        probes[name] = {
            "fsd_period_rounded": rounded.isoformat(),
            "period_of_report": end.isoformat(),
            "filing_date": filed.isoformat(),
            "actual_days_to_filed": (filed - end).days,
            "rounded_period_to_filed_days": (filed - rounded).days,
            "accession": accession,
            "accepted_et": ts.isoformat(),
            "fsd_clock": fsd.isoformat(),
            "difference_seconds": int(delta.total_seconds()),
        }
    return {
        "master_rows": total,
        "archive_time_fields": rounded_period_note(paths["edgar_fsd"]),
        "fsd_rows": len(sub),
        "fsd_whole_minute_rows": sum(
            datetime.fromisoformat(r["accepted"]).time().isoformat().endswith(":00") for r in sub
        ),
        "by_form": coverage(master, sub),
        "time_probes": probes,
    }


def corporate_actions(paths):
    """Phrase checks for four hand-reviewed filings. Not a terms extraction engine."""
    markers = {
        "linkedin": ["the right to receive cash in an amount equal to $196.00"],
        "celgene": [
            "$50.00 in cash",
            "one share of bristol-myers squibb common stock",
            "one tradeable contingent value right",
        ],
        "penney": ["cancelled without consideration and have no value"],
        "hertz": [
            "issued approximately 3% of the new common stock to holders of the existing common stock",
            "warrants",
            "to former holders",
        ],
    }
    out = {}
    for name, phrases in markers.items():
        page = html.fromstring(paths[name + "_8k"].read_bytes())
        text = " ".join(page.text_content().lower().split())
        require(all(p in text for p in phrases), f"{name}: manually re-check 8-K")
        out[name] = {"terms_check": True}
    for key, cik in (("linkedin", 1271024), ("celgene", 816284)):
        xml = ElementTree.fromstring(paths[key + "_25"].read_bytes())
        require(
            xml.tag == "notificationOfRemoval" and int(xml.findtext("issuer/cik")) == cik,
            "unexpected Form 25",
        )
        out[key]["form_25_signature"] = date.fromisoformat(
            xml.findtext("signatureData/signatureDate")
        ).isoformat()
    return out


def audit(paths):
    return {
        "edgar_2019q1": quarter(paths),
        "microsoft_fy2016": ms_versions(paths),
        "hand_checked_events": corporate_actions(paths),
    }
