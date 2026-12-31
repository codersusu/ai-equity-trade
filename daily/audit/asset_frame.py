"""Assemble SEC annual balance-sheet observations, preserving both fiscal vintages."""

from __future__ import annotations

import csv
import json
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal as D

from . import filings, profitability
from .reading_inputs import checked
from .sources import MB, REFERENCE, ROOT, require

PLAN = ROOT / "spec/asset_growth.json"
REPORT = ROOT / "evidence/asset_growth.json"
ASSETS = "Assets"
LEASE = "OperatingLeaseRightOfUseAsset"
TAGS = (ASSETS, LEASE)
BASE = "https://www.sec.gov/files/dera/data/financial-statement-data-sets/"
SHARED = {2019: "edgar_fsd", 2020: "edgar_fsd_next"}
FILINGS = (2018, 2019, 2020, 2021)


def files(sources, fetch):
    spec = json.loads(PLAN.read_bytes())
    urls = [BASE + f"{year}q1.zip" for year in FILINGS]
    require(spec["sources"] == urls and tuple(spec["fields"]) == TAGS, "unexpected asset plan")
    require(set(sources) == {"2018", "2021"}, "unexpected annual archive")
    main = json.loads(REFERENCE.read_bytes())["sources"]
    hashes = {k: main[k]["sha256"] for k in SHARED.values()}
    output = {}
    for year, url in zip(FILINGS, urls, strict=True):
        row = main[SHARED[year]] if year in SHARED else sources[str(year)]
        require(row["url"] == url, "annual source not registered")
        output[year - 1] = checked(row, 150 * MB, fetch)
    return hashes, output


def decode(status, values, field, key):
    """Do not resolve multiple facts by row position, even when they agree."""
    facts = values.get(key, [])
    if len(facts) != 1:
        status[field]["ambiguous" if facts else "unavailable"] += 1
        return None
    status[field]["reported"] += 1
    return facts[0]


def parse_facts(rows, selected, shown, year):
    dates = {f"{year}1231": "", f"{year - 1}1231": "prior_"}
    values = defaultdict(list)
    blank = Counter()
    for r in rows:
        key = (r["adsh"], r["tag"], r["version"])
        if (
            key not in shown
            or r["ddate"] not in dates
            or r["qtrs"] != "0"
            or r["uom"] != "USD"
            or r["segments"]
            or r["coreg"]
        ):
            continue
        field = dates[r["ddate"]] + r["tag"]
        if not r["value"]:
            blank[field] += 1
            continue
        v = D(r["value"])
        require(v.is_finite(), "non-finite asset value")
        values[r["adsh"], field].append(v)
    status = {p + t: Counter() for p in dates.values() for t in TAGS}
    firm = {}
    for acc, meta in selected.items():
        cik = int(meta["cik"])
        stamp = datetime.fromisoformat(meta["accepted"])
        require(cik > 0 and cik not in firm and stamp.tzinfo is None, "bad annual identity")
        require(f"{year + 1}0101" <= meta["filed"] <= f"{year + 1}0331", "filing not in Q1")
        firm[cik] = {
            "adsh": acc,
            "accepted": stamp,
            "cik": cik,
            "sic": int(meta["sic"]),
            "fy": meta["fy"],
            "fye": meta["fye"],
            **{f: decode(status, values, f, (acc, f)) for f in status},
        }
    return {
        "amounts": {k: dict(v) for k, v in status.items()},
        "blank_facts": dict(blank),
        "fy_label_other": sum(r["fy"] != str(year) for r in firm.values()),
        "fye_other_than_1231": sum(r["fye"] != "1231" for r in firm.values()),
    }, firm


def load(path, year):
    filings.rounded_period_note(path)
    selected, funnel = profitability.filter_cohort(
        profitability.table(path, "sub", 8), f"{year}1231"
    )
    require(len(selected) > 0, "no annual filings")
    # Both fields belong on the balance sheet, excluding parenthetical presentations.
    shown = profitability.map_statements(
        profitability.table(path, "pre", 200), selected, {k: "assets" for k in TAGS}
    )
    lines = filings.read_member(path, "num.txt", 660 * MB)
    names = next(lines).rstrip("\r\n").split("\t")
    require(names[:2] == ["adsh", "tag"], "unexpected numeric header")
    rows = csv.DictReader(
        (line for line in lines if line.partition("\t")[2].partition("\t")[0] in TAGS),
        fieldnames=names,
        delimiter="\t",
        quoting=csv.QUOTE_NONE,
    )
    info, firm = parse_facts(rows, selected, shown, year)
    require(funnel["retained"] == len(firm), "count mismatch")
    return {"flow": funnel, **info}, firm
