"""Frozen files for retrospective date checks. No prices or rates used.

See DATA.md for notices and the conditions on source material.
"""

import json
import os
import re
import tempfile
import time
from collections import Counter
from datetime import date
from pathlib import Path
from zipfile import ZipFile

from . import archive_closes, cadence, settlement
from .reading_inputs import checked
from .sources import (
    CACHE,
    MB,
    REFERENCE,
    ROOT,
    URLS,
    digest,
    read_public,
    require,
)

PLAN = ROOT / "spec" / "settlement_clock.json"
COVERAGE = ROOT / "spec" / "settlement_coverage.json"
GAPS = ROOT / "spec" / "settlement_gaps.json"
REPORT = ROOT / "evidence" / "settlement_clock.json"
EARLIEST = date(2004, 3, 22)
FIRST = date(2004, 1, 1)
LAST = date(2021, 12, 31)
APRIL = date(2004, 4, 1)
EFFR = (
    "https://markets.newyorkfed.org/api/rates/unsecured/effr/search.json"
    "?startDate=2004-01-01&endDate=2021-12-31&type=rate"
)
NOTICE = (
    "© 2026 Federal Reserve Bank of New York. Content from the New York Fed subject to "
    "the Terms of Use at newyorkfed.org. The Effective Federal Funds Rate is subject "
    "to the Terms of Use posted at newyorkfed.org. The New York Fed is not responsible "
    "for publication of the Effective Federal Funds Rate by AI Equity Trade, does not "
    "sanction or endorse any particular republication, and has no liability for your use. "
    "Only the effective dates are used here. All comparisons are the project's own."
)


def cns_urls():
    """Full 2004–2021 public SEC directory. Several archive folders coexist."""
    base = "https://www.sec.gov/files/"
    early = base + "data/frequently-requested-foia-document-fails-deliver-data/"
    modern = base + "data/fails-deliver-data/"
    relocated = base + "node/add/data_distribution/"
    urls = {}
    for year in range(2004, 2010):
        for q in range(1, 5):
            part = f"{year}q{q}"
            if part <= "2009q2":
                folder = modern if part == "2004q1" else early
                urls[part] = f"{folder}cnsp_sec_fails_{part}.zip"
    for year in range(2009, 2022):
        for month in range(1, 13):
            for half in "ab":
                part = f"{year}{month:02d}{half}"
                if part < "200907a":
                    continue
                folder = early if part < "201706b" else modern
                if "202002a" <= part <= "202004b":
                    folder = relocated
                suffix = "_0" if part == "201910a" else ""
                urls[part] = f"{folder}cnsfails{part}{suffix}.zip"
    return urls


def previous():
    master = json.loads(REFERENCE.read_bytes())["sources"]
    urls = cns_urls()
    by_url = {v["url"]: k for k, v in master.items()}
    mapping = {p: by_url[url] for p, url in urls.items() if url in by_url}
    links = {k: master[k] for k in ("cal_XNYS", *mapping.values())}
    require(
        len(urls) == len(set(urls.values())) == 322
        and len(mapping) == 82
        and all(links[k]["url"] == URLS[k] for k in links),
        "primary URL coverage changed",
    )
    return mapping, links


def bank_input(meta, fetch=False, cache=CACHE):
    sha = meta["sha256"]
    require(
        meta["url"] == EFFR and re.fullmatch(r"[a-f0-9]{64}", sha) and 0 < meta["bytes"] <= 4 * MB,
        "invalid EFFR descriptor",
    )
    path = cache / "objects" / sha
    if fetch and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as work:
            temp = Path(work) / "effr"
            with temp.open("wb") as file:
                read_public(EFFR, file, 4 * MB)
            require(digest(temp) == sha, "different EFFR vintage, keep original")
            os.replace(temp, path)
    require(
        path.is_file() and path.stat().st_size == meta["bytes"] and digest(path) == sha,
        "missing or changed EFFR file",
    )
    return path


def bank_days(path):
    records = json.loads(path.read_bytes())["refRates"]
    require(records and all(r["type"] == "EFFR" for r in records), "EFFR schema or instrument")
    labels = [date.fromisoformat(r["effectiveDate"]) for r in records]
    require(
        labels == sorted(set(labels), reverse=True)
        and all(t.weekday() < 5 for t in labels)
        and labels[0] == LAST
        and labels[-1] == date(2004, 1, 2),
        "date coverage or duplication",
    )
    return set(labels)


def inputs(extra, fetch=False, cache=CACHE):
    mapping, links = previous()
    hashes = {k: v["sha256"] for k, v in links.items()}
    urls = cns_urls()
    expected = {k: v for k, v in urls.items() if k not in mapping}
    require(
        {k: v["url"] for k, v in extra.items()} == dict(expected, effr=EFFR),
        "different funding evidence set",
    )
    x = checked(links["cal_XNYS"], 12 * MB, fetch, cache)
    sessions, _ = cadence.read_calendar(x)
    effr = bank_days(bank_input(extra["effr"], fetch, cache))
    paths = {}
    for part in urls:
        meta = links[mapping[part]] if part in mapping else extra[part]
        if fetch and not (cache / "objects" / meta["sha256"]).exists():
            time.sleep(1.15)  # in addition to the delay in read_public
        paths[part] = checked(meta, 32 * MB, fetch, cache)
    return hashes, paths, sessions, effr


def member(stream, first, last):
    """Date labels and trailer checks only. Dates are local civil dates."""
    require(stream.readline().strip() == settlement.HEADER, "changed SEC layout")
    stamp = {}
    totals = Counter()
    duplicate = []
    tail = []
    end = False
    quantity = 0
    for line in stream:
        raw = line.rstrip(b"\r\n")
        if raw in (b"", b"\x1a"):
            end = True
            continue
        require(not end, "data after end marker")
        if raw.startswith(b"Trailer "):
            tail.append(raw.strip())
            continue
        require(not tail, "data after trailer")
        cells = raw.split(b"|")
        if len(cells) != 6:
            # A few descriptions include a bar. Trust only the date and quantity,
            # then reconcile aggregate quantities and line count with the trailer.
            known = first.year in (2004, 2005) or first == date(2021, 4, 15)
            require(len(cells) == 7 and known and len(cells[1]) == 9, "ambiguous fields")
            totals["extra_separator_rows"] += 1
        label, qty = cells[0], cells[3]
        require(len(label) == 8 and label.isdigit() and qty.isdigit(), "bad date or quantity")
        if label not in stamp:
            day = date.fromisoformat(label.decode("ascii"))
            require(first <= day <= last and day.weekday() < 5, "CNS date outside expected span")
            stamp[label] = day
        if label == b"20040401":
            duplicate.append(raw)
        quantity += int(qty)
        totals["rows"] += 1
    require(stamp and totals["rows"] > 0, "empty archive member")
    no_tail = date(2008, 9, 1) <= first <= date(2009, 6, 30)
    expected = [
        f"Trailer record count {totals['rows']}".encode(),
        f"Trailer total quantity of shares {quantity}".encode(),
    ]
    require(tail == ([] if no_tail else expected), "missing, unexpected or inconsistent trailer")
    totals["without_trailer"] += int(no_tail)
    totals["members"] += 1
    return totals, set(stamp.values()), duplicate


def expected_members(part):
    """Keep the original three singular filenames. Never accept arbitrary aliases."""
    plan = archive_closes.members(part)
    if part == "2004q1":
        return {"cnsp_sec_fails_200403.txt": (EARLIEST, APRIL)}
    if part in {"201305a", "201305b", "201306b"}:
        return {f"cnsfail{part}.txt": plan[f"cnsfails{part}.txt"]}
    return plan


def one_archive(path, part):
    stats = Counter(archives=1)
    dates = set()
    overlap = []
    plan = expected_members(part)
    with ZipFile(path) as z:
        require(sorted(z.namelist()) == sorted(plan), "unexpected SEC members in " + part)
        for info in z.infolist():
            require(0 < info.file_size <= 64 * MB, "large archive member")
            with z.open(info) as member_stream:
                counts, days, shared = member(member_stream, *plan[info.filename])
            require(not (dates & days), "overlap inside one archive")
            stats.update(counts)
            dates.update(days)
            overlap.extend(shared)
    return stats, dates, overlap


def combine(paths):
    require(set(paths) == set(cns_urls()), "incomplete archives")
    dates = set()
    overlap = None
    totals = Counter()
    for part, path in sorted(paths.items()):
        stats, days, shared = one_archive(path, part)
        totals.update(stats)
        if part == "2004q1":
            require(
                len(shared) == 2826 and min(days) == EARLIEST and max(days) == APRIL,
                "changed partial quarter",
            )
            overlap = shared
        elif part == "2004q2":
            require(overlap == shared and len(shared) == 2826, "April overlap changed")
            totals["duplicate_rows"] += len(shared)
        else:
            require(not shared, "unexpected duplicate")
        require((dates & days) == ({APRIL} if part == "2004q2" else set()), "unexplained overlap")
        dates.update(days)
    totals["deduplicated_rows"] = totals["rows"] - totals["duplicate_rows"]
    require(
        totals["members"] == 364 and min(dates) == EARLIEST and max(dates) == LAST,
        "partial date coverage",
    )
    return dict(totals), dates
