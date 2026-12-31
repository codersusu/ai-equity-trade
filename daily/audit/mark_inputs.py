"""Optional one-quarter, point-in-time fund mark checks. Never export row data."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from decimal import Decimal as D
from xml.etree import ElementTree as ET

from . import history, holdings, international, markets, valuation
from .sources import CACHE, COUNTRY_FUNDS, REFERENCE, ROOT, digest, require

PLAN = ROOT / "spec" / "nport_currency.json"
RESULTS = ROOT / "evidence" / "fund_marks.json"
STUDY = json.loads(PLAN.read_bytes())
DATES = tuple(date.fromisoformat(x) for x in STUDY["us"]["report_dates"])
EWC_CIK, EWC_SERIES, EWC_ACC, _, _ = COUNTRY_FUNDS["EWC"]
MAIN_INPUTS = (
    "intl_ewc",
    "form13_blackrock_cover",
    "form13_blackrock_table",
    "form13_jpmorgan_cover",
    "form13_jpmorgan_table",
    "boc_cad_week",
    "cal_XNYS",
    "bars_spy",
    "bars_qqq",
    "bars_aapl",
)


def main_inputs(cache=CACHE):
    ref = json.loads(REFERENCE.read_bytes())["sources"]
    paths = {}
    ids = {}
    for name in MAIN_INPUTS:
        meta = ref[name]
        sha = meta["sha256"]
        require(re.fullmatch(r"[a-f0-9]{64}", sha), "bad anchor fingerprint")
        path = cache / "objects" / sha
        require(
            path.is_file() and path.stat().st_size == meta["bytes"] and digest(path) == sha,
            f"need the frozen {name} via the main audit first",
        )
        paths[name] = path
        ids[name] = sha
    return paths, ids


@dataclass(frozen=True)
class Mark:
    units: D
    usd: D
    rate: D | None = None

    def __post_init__(self):
        require(
            self.units.is_finite() and self.units > 0 and self.usd.is_finite() and self.usd > 0,
            "positive share amounts only",
        )
        require(
            self.rate is None or self.rate.is_finite() and self.rate > 0, "invalid exchange rate"
        )

    @property
    def price(self):
        return self.usd / self.units

    @property
    def in_local_units(self):
        return self.price * self.rate if self.rate is not None else None


@dataclass(frozen=True)
class Canadian:
    cusip: str | None
    mark: Mark
    issuer: str


def cusip(value):
    return value if valuation.valid_key(value) else None


def ewc(path):
    rows = holdings.extract(path, EWC_CIK, EWC_SERIES, str(DATES[0]))
    basis = {}
    missing = 0
    selected = []
    for row in rows:
        status, price = international.assess(row, "CAD")
        if status != "used":
            continue
        selected.append(row)
        key = row.find("{*}identifiers/{*}isin")
        isin = key.get("value", "") if key is not None else ""
        if not re.fullmatch("CA[A-Z0-9]{9}[0-9]", isin):
            missing += 1
            continue
        require(isin not in basis, "ambiguous EWC holding")
        amount = Mark(
            D(row.findtext("{*}balance")),
            D(row.findtext("{*}valUSD")),
            D(row.find("{*}currencyConditional").get("exchangeRt")),
        )
        require(amount.price == price, "different share denomination")
        basis[isin] = Canadian(cusip(row.findtext("{*}cusip")), amount, row.findtext("{*}name"))
    require(len(selected) == 86 and not missing, "EWC denominator or keys changed")
    usable = [t.cusip for t in basis.values() if t.cusip]
    require(len(usable) == len(set(usable)), "duplicated secondary key")
    return basis


def american(paths):
    issuers = {}
    for manager in ("blackrock", "jpmorgan"):
        prefix = "form13_" + manager
        totals = valuation.check_cover(
            ET.parse(paths[prefix + "_cover"]).getroot(), valuation.MANAGERS[manager][0]
        )
        _, found = valuation.read_table(paths[prefix + "_table"], totals)
        require(set(found) == set(valuation.ANCHORS), "incomplete US anchors")
        for sym, key in found.items():
            require(issuers.setdefault(key, sym) == sym, "conflicting security keys")
    require(len(issuers) == 3, "ambiguous US instruments")
    sessions = history.session_dates(paths["cal_XNYS"])
    last = {d: max(x for x in sessions if x <= d) for d in DATES}
    closes = {}
    for sym in issuers.values():
        sample = markets.bar_window(paths["bars_" + sym], min(last.values()), max(last.values()))
        for report, d in last.items():
            closes[(report, sym)] = sample[d]
    return issuers, last, closes


@dataclass(frozen=True)
class Report:
    date: date
    filed: date
    cik: int
    series: str
    form: str


def extract(z, name):
    """Stream plain, tab-delimited data. Stop on schema defects rather than dropping lines."""
    filename = name + ".tsv"
    require(z.namelist().count(filename) == 1, "missing or duplicate table")
    bound = {
        "SUBMISSION": 2,
        "REGISTRANT": 4,
        "FUND_REPORTED_INFO": 10,
        "FUND_REPORTED_HOLDING": 800,
        "IDENTIFIERS": 240,
    }[name]
    require(z.getinfo(filename).file_size < bound * 1024**2, "oversize table")
    with z.open(filename) as stream:
        header = stream.readline().decode("utf-8-sig").strip().split("\t")
        require(len(header) == len(set(header)), "ambiguous table header")
        yield header
        n = len(header)
        for row in stream:
            fields = row.rstrip(b"\r\n").split(b"\t")
            require(len(fields) == n, f"malformed {name} row")
            yield fields


def projection(z, table, columns):
    gen = extract(z, table)
    names = next(gen)
    indexes = [names.index(f) for f in ("ACCESSION_NUMBER", *columns)]
    result = {}
    for row in gen:
        accession, *values = (row[i].decode("ascii") for i in indexes)
        require(
            re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession) and accession not in result,
            "invalid or repeated form",
        )
        result[accession] = values
    return result


def stamp(value):
    # The source month names are English, regardless of the runtime locale.
    d, m, y = value.split("-")
    month = [
        "JAN",
        "FEB",
        "MAR",
        "APR",
        "MAY",
        "JUN",
        "JUL",
        "AUG",
        "SEP",
        "OCT",
        "NOV",
        "DEC",
    ].index(m) + 1
    return date(int(y), month, int(d))


def group_reports(z):
    subs = projection(z, "SUBMISSION", ["REPORT_DATE", "FILING_DATE", "SUB_TYPE"])
    who = projection(z, "REGISTRANT", ["CIK"])
    series = projection(z, "FUND_REPORTED_INFO", ["SERIES_ID"])
    require(subs.keys() == who.keys() == series.keys(), "unmatched filings")
    reports = {}
    table = Counter()
    for acc, (d, filed, form) in subs.items():
        rec = Report(stamp(d), stamp(filed), int(who[acc][0]), series[acc][0], form)
        require(form in ("NPORT-P", "NPORT-P/A") and rec.filed >= rec.date, "date or form")
        reports[acc] = rec
        table[f"{rec.date}_{form}"] += 1
    return reports, dict(table)


def unique_reports(reports):
    totals = Counter((r.cik, r.series, r.date) for r in reports.values() if r.form == "NPORT-P")
    reasons = Counter()
    out = {}
    for acc, r in reports.items():
        if r.form != "NPORT-P":
            reasons["amended"] += 1
        elif r.date not in DATES:
            reasons["different_report_date"] += 1
        elif r.cik <= 0 or not re.fullmatch("S[0-9]{9}", r.series):
            reasons["unknown_cik_or_series"] += 1
        elif totals[(r.cik, r.series, r.date)] > 1:
            reasons["nonunique_original"] += 1
        else:
            reasons["eligible"] += 1
            out[acc] = r
    require(len(reports) == sum(reasons.values()), "unaccounted reports")
    return out, dict(reasons)
