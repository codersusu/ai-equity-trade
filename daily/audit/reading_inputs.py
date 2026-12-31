"""Reconstruct the prespecified 8-K frame from a quarter index. No outcome labels."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin

from lxml import html

from . import filings, reading, sources
from .sources import CACHE, MB, ROOT, digest, filing_index, read_public, require

PLAN = json.loads(reading.PLAN.read_bytes())
FRAME = PLAN["frame"]
SAMPLE = ROOT / "evidence" / "reading_sample.json"
PICKS = ROOT / "evidence" / "reading_picks.json"


def frame(path):
    daily = FRAME["dates"]
    records, _ = filings.parse_master(
        filings.read_member(path, "master.idx", 50 * MB), [FRAME["form"]]
    )
    seen = set()
    counts = {}
    sample = {}
    for i, day in enumerate(daily):
        pool = []
        for acc, ids in records[FRAME["form"]].items():
            if len(ids) != 1:
                continue
            cik, d = next(iter(ids))
            if d.isoformat() != day:
                continue
            rank = hashlib.sha256(f"{FRAME['salt']}|{acc}".encode("ascii")).hexdigest()
            pool.append((rank, acc, cik))
        picked = 0
        for rank, acc, cik in sorted(pool):
            if cik in seen:
                continue
            seen.add(cik)
            picked += 1
            key = f"{chr(65 + i)}{picked:02d}"
            sample[key] = {"filed": day, "accession": acc, "cik": cik, "order_sha256": rank}
            if picked == FRAME["n_each"]:
                break
        counts[day] = {"single_cik_original_accessions": len(pool), "selected": picked}
    return counts, sample


def attachment(raw, row):
    acc, cik = row["accession"], row["cik"]
    page = html.fromstring(raw, parser=html.HTMLParser(no_network=True))
    require(acc in page.text_content(), "unexpected filing index")
    has_item = bool(re.search(r"\bItem\s+2\.02\b", page.text_content(), re.IGNORECASE))
    if not has_item:
        return "no_item_202", None
    base = filing_index(cik, acc)
    for tr in page.xpath("//table[@summary='Document Format Files']//tr[td]"):
        cells = tr.xpath("./td")
        if len(cells) < 4:
            continue
        kind = cells[3].text_content().strip()
        if not re.fullmatch(r"EX-99(?:[.-](?:0|0?1))?", kind, re.IGNORECASE):
            continue
        for href in cells[2].xpath(".//a/@href"):
            # Some SEC indices point the browser at its iXBRL viewer rather than the file.
            href = re.sub(r"^/ix(?:viewer/[^?]+)?\?doc=", "", href)
            if not re.search(r"\.(?:html?|txt)$", href, re.IGNORECASE):
                continue
            url = urljoin(base, href)
            check_exhibit_url(url, row)
            return "eligible", url
    return "no_eligible_exhibit", None


def check_exhibit_url(url, row):
    allowed = filing_index(row["cik"], row["accession"]).rsplit("/", 1)[0] + "/"
    require(
        url.startswith(allowed)
        and re.fullmatch(r"[a-zA-Z0-9._-]+\.(?:html?|txt)", url[len(allowed) :], re.IGNORECASE),
        "exhibit outside the SEC filing directory",
    )


def retrieve(url, limit, cache=CACHE):
    """Call only for the fixed SEC addresses validated by the frame or reference logic."""
    require(url.startswith("https://www.sec.gov/"), "only SEC primary sources")
    objects = cache / "objects"
    objects.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=cache) as d:
        path = Path(d) / "input"
        with path.open("wb") as target:
            read_public(url, target, limit)
        sha = digest(path)
        size = path.stat().st_size
        require(0 < size <= limit, "invalid input size")
        os.replace(path, objects / sha)
    return {
        "url": url,
        "bytes": size,
        "sha256": sha,
        "retrieved_utc": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def checked(meta, limit, allow_fetch=False, cache=CACHE):
    sha = meta["sha256"]
    require(
        re.fullmatch(r"[a-f0-9]{64}", sha) and 0 < meta["bytes"] <= limit, "bad file descriptor"
    )
    path = cache / "objects" / sha
    if allow_fetch and not path.exists():
        # The two clock audits also need this exact pinned calendar, which is not
        # on EDGAR. Use its named primary download without broadening retrieve().
        if meta["url"] == sources.URLS["cal_XNYS"]:
            observed = sources.fetch("cal_XNYS", cache)
        else:
            observed = retrieve(meta["url"], limit, cache)
        require(observed["sha256"] == sha, "changed input version, keep the old manifest")
    require(
        path.is_file() and path.stat().st_size == meta["bytes"] and digest(path) == sha,
        "missing or changed item, obtain the specified version before replay",
    )
    return path


def replay(manifest, allow_fetch=False, cache=CACHE):
    require(
        manifest["reader_sha256"] == digest(reading.CODE)
        and manifest["spec_sha256"] == digest(reading.PLAN),
        "frozen rule or trial changed",
    )
    index = manifest["master"]
    require(index["url"] == FRAME["source"], "changed 8-K frame")
    counts, rows = frame(checked(index, 12 * MB, allow_fetch, cache))
    require(manifest["frame"] == counts and set(rows) == set(manifest["cases"]), "sample differs")
    inputs = {}
    flow = Counter()
    for key, row in rows.items():
        rec = manifest["cases"][key]
        require(rec["filing"] == row, "changed case")
        flow[rec["status"]] += 1
        if rec["status"] == "index_unavailable":
            require(rec.get("failures") and "index" not in rec, "missing failure record")
            continue
        page = rec["index"]
        url = filing_index(row["cik"], row["accession"])
        require(page["url"] in {url, url[:-1]}, "changed filing index URL")
        index_path = checked(page, 2 * MB, allow_fetch, cache)
        status, ex = attachment(index_path.read_bytes(), row)
        if rec["status"] == "exhibit_unavailable":
            require(ex and rec.get("failures") and "exhibit" not in rec, "missing failure record")
            continue
        require(status == rec["status"], "eligibility changed")
        if ex:
            meta = rec["exhibit"]
            require(meta["url"] == ex, "different exhibit")
            material = reading.excerpt(checked(meta, 12 * MB, allow_fetch, cache).read_bytes())
            require(material.digest == rec["masked_sha256"], "evidence changed")
            inputs[key] = material
    require(dict(flow) == manifest["flow"], "bad sample counts")
    return inputs


def rules(evidence):
    def item(result):
        if result is None:
            return None
        index, sign = result
        require(index in evidence.amounts and sign in {-1, 1}, "invalid selected token")
        return [index, sign]

    return {
        "proximity": item(reading.proximity(evidence.masked)),
        "contextual": item(reading.contextual(evidence.masked)),
    }
