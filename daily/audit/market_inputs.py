"""Inputs for the published market loss and recovery checks. No executable prices."""

import csv
import json
import os
import re
import tempfile
from decimal import Decimal
from itertools import islice
from pathlib import Path
from zipfile import ZipFile

from .factor_audit import COLUMNS, REGIONS, key
from .sources import CACHE, MB, REFERENCE, ROOT, digest, read_public, require

PLAN = ROOT / "spec" / "market_horizons.json"
RESULTS = ROOT / "evidence" / "market_horizons.json"
CPI = {
    "cpi_us": "https://download.bls.gov/pub/time.series/cu/cu.data.1.AllItems",
    "cpi_fred": "https://fred.stlouisfed.org/graph/fredgraph.csv?id=CPIAUCNS&cosd=1926-06-01&coed=2011-12-01",
}
US = (192607, 201112)
COMMON = (199101, 201112)
ARCHIVES = ("ff_2020", "ff_2021", "ff_2024", "ff_2025")


def months(first, last):
    require(first <= last and all(1 <= i % 100 <= 12 for i in [first, last]), "bad month range")
    return [
        y * 100 + m
        for y in range(first // 100, last // 100 + 1)
        for m in range(1, 13)
        if first <= y * 100 + m <= last
    ]


def preceding(month):
    return month - (89 if month % 100 == 1 else 1)


def scaled(token, scale):
    """Integer basis points or CPI thousandths, exact at published precision."""
    token = token.strip()
    require(re.fullmatch(r"-?\d{1,5}(?:\.\d{1,6})?", token), "not a published decimal")
    value = Decimal(token)
    require(value not in (Decimal("-99.99"), Decimal(-999)), "missing value")
    number = value * scale
    require(number == int(number), "precision changed")
    return int(number)


def parse_cpi(lines, source, first=192606, last=201112):
    require(source in CPI, "unknown CPI source")
    bls = source == "cpi_us"
    expected = (
        ["series_id", "year", "period", "value", "footnote_codes"]
        if bls
        else ["observation_date", "CPIAUCNS"]
    )
    reader = csv.reader(lines, delimiter="\t" if bls else ",")
    require([s.strip() for s in next(reader, [])] == expected, "CPI heading changed")
    levels = {}
    for row in reader:
        if not row:
            continue
        if bls:
            if row[0].strip() != "CUUR0000SA0":
                continue
            require(len(row) == len(expected), "CPI columns")
            _, year, period, value, note = (s.strip() for s in row)
            if period == "M13":  # Annual average, not a calendar month
                continue
            require(re.fullmatch(r"\d{4}M(?:0[1-9]|1[0-2])", year + period), "CPI month")
            month = int(year + period[1:])
        else:
            require(len(row) == len(expected) and re.fullmatch(r"\d{4}-\d\d-01", row[0]), "CPI day")
            month, value, note = int(row[0][:7].replace("-", "")), row[1], ""
        if first <= month <= last:
            require(not note and month not in levels, "CPI duplicate or footnote")
            levels[month] = scaled(value, 1000)
            require(levels[month] > 0, "CPI must be positive")
    require(list(levels) == months(first, last), "missing or unordered CPI month")
    return levels


def read_block(lines, stamp, first, last):
    require(stamp + " database" in next(lines, ""), "wrong research archive date")
    for line in islice(lines, 32):
        if line.strip().startswith(","):
            require(tuple(c.strip() for c in line.split(",")) == COLUMNS["market"], "market fields")
            break
    else:
        raise ValueError("monthly columns not found")
    mkt = {}
    for line in lines:
        fields = line.strip().split(",")
        require(len(fields) == 5 and re.fullmatch(r"\d{6}", fields[0].strip()), "market format")
        period = int(fields[0])
        if period < first:
            require(not mkt, "before start after a requested observation")
            continue
        require(period <= last and period not in mkt, "unexpected month")
        excess, short = scaled(fields[1], 100), scaled(fields[4], 100)
        require(10000 + excess + short > 1 and 10000 + short > 0, "nonpositive gross factor")
        mkt[period] = (excess + short, short)
        if period == last:
            break
    require(list(mkt) == months(first, last), "incomplete or unordered monthly data")
    return mkt


def market(path, stamp, window):
    with ZipFile(path) as z:
        names = z.namelist()
        require(len(names) == 1 and names[0].lower().endswith(".csv"), "one CSV expected")
        require(0 < z.getinfo(names[0]).file_size < 2 * MB, "unexpected market size")
        with z.open(names[0]) as f:
            return read_block((row.decode("ascii") for row in f), stamp, *window)


def local(meta, fetch=False):
    sha = meta["sha256"]
    require(re.fullmatch(r"[a-f0-9]{64}", sha) and 0 < meta["bytes"] <= 20 * MB, "bad input")
    path = CACHE / "objects" / sha
    if fetch and not path.exists():
        require(meta["url"] in CPI.values(), "only two fixed CPI addresses")
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=CACHE) as folder:
            tmp = Path(folder) / "download"
            with tmp.open("wb") as target:
                read_public(meta["url"], target, 20 * MB)
            require(
                digest(tmp) == sha and tmp.stat().st_size == meta["bytes"], "CPI version changed"
            )
            os.replace(tmp, path)
    require(
        path.is_file() and path.stat().st_size == meta["bytes"] and digest(path) == sha,
        "missing input or changed vintage, see README",
    )
    return path


def inputs(cpi_meta, fetch=False):
    spec = json.loads(PLAN.read_bytes())
    require(
        tuple(spec["sources"]["us_archives"]) == ARCHIVES
        and spec["windows"]
        == {"us_long": list(US), "all_four": list(COMMON), "holding_months": [12, 120]}
        and spec["sources"]["cpi_id"] == "CUUR0000SA0"
        and cpi_meta.keys() == CPI.keys(),
        "scope changed",
    )
    cpi = {}
    for name, url in CPI.items():
        require(spec["sources"][name] == url == cpi_meta[name]["url"], "wrong CPI series")
        with local(cpi_meta[name], fetch).open(encoding="ascii", newline="") as f:
            cpi[name] = parse_cpi(f, name)
    require(cpi["cpi_us"] == cpi["cpi_fred"], "US CPI sources disagree")
    meta = json.loads(REFERENCE.read_bytes())["sources"]
    hashes, series = {}, {}

    def add(name, k, stamp, window):
        hashes[k] = meta[k]["sha256"]
        series[name] = market(local(meta[k]), stamp, window)

    for name in REGIONS:
        us = name == "US"
        stamp = "202610 CRSP" if us else "202610 Bloomberg"
        add(name, key(name, "market"), stamp, US if us else COMMON)
    for k in ARCHIVES:
        add(k, k, k[-4:] + "07 CRSP", US)
    return hashes, cpi["cpi_us"], series
