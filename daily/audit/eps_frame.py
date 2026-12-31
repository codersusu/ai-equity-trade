"""Versioned quarterly US GAAP EPS facts. Do not treat SEC period labels as precise dates."""

import csv
import json
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal as D

from . import filings
from .reading_inputs import checked
from .sources import MB, ROOT, require

PLAN = ROOT / "spec/eps_vintages.json"
REPORT = ROOT / "evidence/eps_vintages.json"
ORIGINAL = ROOT / "evidence/reading_results.json"
YEARS = (2018, 2019, 2020, 2021)
BASE = "https://www.sec.gov/files/dera/data/financial-statement-data-sets/"
EPS = "EarningsPerShareDiluted"
SHARES = "WeightedAverageNumberOfDilutedSharesOutstanding"
MEASURES = {EPS: ("eps", "USD"), SHARES: ("shares", "shares")}
METRICS = ("eps", "comparative_eps", "shares", "comparative_shares")


def urls():
    return {str(y): BASE + f"{y}q3.zip" for y in YEARS}


def files(extra, fetch):
    old = json.loads(ORIGINAL.read_bytes())["reference_archive"]
    needed = urls()
    require(set(extra) == needed.keys() - {"2019"}, "unexpected FSD quarter")
    sources = {**extra, "2019": old}
    for year, meta in sources.items():
        require(meta["url"] == needed[year], "wrong financial statement data source")
    return {int(y): checked(sources[y], 150 * MB, fetch) for y in sorted(sources)}, old["sha256"]


def submissions(rows, year):
    tests = [
        ("original_10q", lambda r: r["form"] == "10-Q"),
        ("period_label", lambda r: r["period"] == f"{year}0630"),
        ("fiscal_year", lambda r: r["fy"] == str(year)),
        ("fiscal_q2", lambda r: r["fp"] == "Q2"),
        ("december_end", lambda r: r["fye"] == "1231"),
        ("single_issuer", lambda r: r["nciks"] == "1"),
        ("in_quarter", lambda r: f"{year}0701" <= r["filed"] <= f"{year}0930"),
        ("positive_cik", lambda r: r["cik"].isdigit() and int(r["cik"]) > 0),
    ]
    funnel = {name: 0 for name, _ in tests}
    groups = defaultdict(list)
    for r in rows:
        for label, check in tests:
            if not check(r):
                break
            funnel[label] += 1
        else:
            issuer = int(r["cik"])
            stamp = datetime.fromisoformat(r["accepted"])
            require(
                stamp.tzinfo is None and r["prevrpt"] in {"0", "1"}, "acceptance or flag schema"
            )
            groups[issuer].append(
                {
                    "cik": issuer,
                    "accession": r["adsh"],
                    "filed": r["filed"],
                    "accepted": stamp.isoformat(),
                    "amended_flag": int(r["prevrpt"]),
                }
            )
    usable = {k: g[0] for k, g in groups.items() if len(g) == 1}
    funnel["grouped_issuers"] = len(groups)
    funnel["multiple_issuers_excluded"] = len(groups) - len(usable)
    funnel["unique_10q"] = len(usable)
    require(len({v["accession"] for v in usable.values()}) == len(usable), "nonunique accession")
    return funnel, usable


def facts(rows, accessions, year):
    periods = {f"{year}0630": "", f"{year - 1}0630": "comparative_"}
    found = defaultdict(lambda: defaultdict(set))
    for r in rows:
        if (
            r["adsh"] not in accessions
            or r["tag"] not in MEASURES
            or r["qtrs"] != "1"
            or r["ddate"] not in periods
            or r["segments"]
            or r["coreg"]
            or not r["value"]
            or not r["version"].startswith("us-gaap/")
        ):
            continue
        field, unit = MEASURES[r["tag"]]
        if r["uom"] != unit:
            continue
        amount = D(r["value"])
        require(amount.is_finite(), "non-finite amount")
        found[r["adsh"]][periods[r["ddate"]] + field].add(amount)
    return found


def combine(usable, found):
    statuses = {name: Counter() for name in METRICS}
    for row in usable.values():
        group = found.get(row["accession"], {})
        for name in METRICS:
            vals = group.get(name, set())
            key = "unique" if len(vals) == 1 else "conflict" if vals else "missing"
            statuses[name][key] += 1
            row[name] = next(iter(vals)) if key == "unique" else None
    return {
        k: {kind: c[kind] for kind in ("unique", "missing", "conflict")}
        for k, c in statuses.items()
    }


def load(path, year):
    require(year in YEARS, "unguarded quarter")
    precision = filings.rounded_period_note(path)

    def table(lines):
        return csv.DictReader(lines, delimiter="\t", quoting=csv.QUOTE_NONE)

    funnel, usable = submissions(table(filings.read_member(path, "sub.txt", 10 * MB)), year)
    accessions = {v["accession"] for v in usable.values()}

    def filtered():
        lines = filings.read_member(path, "num.txt", 720 * MB)
        header = next(lines)
        require(
            header.startswith("adsh\ttag\tversion\tddate\tqtrs\tuom\tsegments\tcoreg\tvalue\t"),
            "NUM layout",
        )
        yield header
        for line in lines:
            if line[:20] in accessions and (f"\t{EPS}\t" in line or f"\t{SHARES}\t" in line):
                yield line

    coverage = combine(usable, facts(table(filtered()), accessions, year))
    info = {
        "precision": precision,
        "selection": funnel,
        "facts": coverage,
        "later_flagged_amended": sum(r["amended_flag"] for r in usable.values()),
    }
    return info, usable
