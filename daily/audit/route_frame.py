"""Independent 2016 and 2018 8-K excerpts. Do not look up answers here."""

import hashlib
import json
import re
from collections import Counter
from datetime import date

from . import eps_grammar as grammar
from . import filings, reading
from . import reading_inputs as intro
from . import replication_frame as other
from .sources import MB, ROOT, digest, filing_index, require

PLAN = ROOT / "spec/reading_routes.json"
SAMPLE = ROOT / "evidence/route_sample.json"
PICKS = ROOT / "evidence/route_picks.json"
REPORT = ROOT / "evidence/route_results.json"
MASTERS = {
    y: f"https://www.sec.gov/Archives/edgar/full-index/{y}/QTR3/master.zip" for y in (2016, 2018)
}
ROUTES = ("proximity", "contextual", "grammar", "assistant", "fallback", "confirmed")


def excluded():
    old = json.loads(intro.SAMPLE.read_bytes())["cases"]
    prior = json.loads(other.SAMPLE.read_bytes())["cases"]
    ciks = {r["filing"]["cik"] for r in old.values()} | {r["cik"] for r in prior.values()}
    require(len(ciks) == 160, "prior frames changed")
    return ciks


def choose(masters, frame, used):
    seen = set(used)
    totals = {}
    selections = {}
    for ix, d in enumerate(frame["dates"]):
        day = date.fromisoformat(d)
        pool = []
        for acc, issuers in masters[day.year].items():
            if len(issuers) == 1:
                cik, filed = next(iter(issuers))
                if filed == day:
                    rank = hashlib.sha256((frame["salt"] + "|" + acc).encode("ascii")).hexdigest()
                    pool.append((rank, acc, cik))
        counts = Counter(single_cik=len(pool))
        for rank, acc, cik in sorted(pool):
            if cik in seen:
                counts["earlier_studies" if cik in used else "repeat"] += 1
                continue
            counts["chosen"] += 1
            key = f"{chr(65 + ix)}{counts['chosen']:02}"
            selections[key] = {"filed": d, "cik": cik, "accession": acc, "order_sha256": rank}
            seen.add(cik)
            if counts["chosen"] == frame["n_each"]:
                break
        totals[d] = dict(counts)
    return totals, selections


def sample(archive):
    frame = json.loads(PLAN.read_bytes())["frame"]
    masters = {}
    for year, url in MASTERS.items():
        path = archive.locate(str(year), url, 20 * MB)
        require(path is not None, "missing 8-K master")
        master, _ = filings.parse_master(filings.read_member(path, "master.idx", 64 * MB), ["8-K"])
        masters[year] = master["8-K"]
    counts, rows = choose(masters, frame, excluded())
    packets = {}
    for key, row in sorted(rows.items()):
        index = archive.locate(key + "_index", filing_index(row["cik"], row["accession"]), 2 * MB)
        if index is None:
            row["status"] = "missing_index"
            continue
        row["status"], url = intro.attachment(index.read_bytes(), row)
        if url:
            exhibit = archive.locate(key + "_exhibit", url, 12 * MB)
            if exhibit is None:
                row["status"] = "missing_exhibit"
                continue
            packet = reading.excerpt(exhibit.read_bytes())
            row["masked_sha256"] = packet.digest
            packets[key] = packet
    return {
        "spec_sha256": digest(PLAN),
        "pilot_sha256": digest(intro.SAMPLE),
        "replication_sha256": digest(other.SAMPLE),
        "grammar_sha256": digest(ROOT / "audit/eps_grammar.py"),
        "mask_sha256": digest(reading.CODE),
        "frame_sha256": digest(ROOT / "audit/route_frame.py"),
        "frame": counts,
        "flow": dict(Counter(r["status"] for r in rows.values())),
        "cases": rows,
        "sources": archive.rows,
    }, packets


def replay(fetch=False):
    saved = json.loads(SAMPLE.read_bytes())
    archive = other.Archive(saved["sources"], fetch)
    observed, packets = sample(archive)
    require(
        observed == saved and archive.used == set(archive.rows), "changed frame or missing source"
    )
    return saved, packets


def policy(simple, context, explicit, pointer):
    """Citations must match both location and sign, even for equal printed amounts."""
    accepted = explicit if explicit is not None and explicit == pointer else None
    choices = (
        simple,
        context,
        explicit,
        pointer,
        pointer if explicit is None else explicit,
        accepted,
    )
    return {k: list(v) if v is not None else None for k, v in zip(ROUTES, choices, strict=True)}


def seal(study, packets, answers):
    require(set(packets) == set(answers), "different set of cases")
    plan = json.loads(PLAN.read_bytes())
    require(tuple(plan["evidence"]["routes"]) == ROUTES, "changed comparison")
    selections = {}
    for k, item in sorted(packets.items()):
        chosen, note = answers[k]
        require(re.fullmatch(r"[a-z0-9_]{2,64}", note), "expected short evidence type")
        if chosen is not None:
            require(
                isinstance(chosen, list)
                and len(chosen) == 2
                and chosen[0] in item.amounts
                and type(chosen[1]) is int
                and chosen[1] in (1, -1),
                "invalid token or sign",
            )
            chosen = tuple(chosen)
        text = grammar.align(item.masked, int(study["cases"][k]["filed"][:4]))
        selections[k] = {
            "masked_sha256": item.digest,
            "category": note,
            "citations": policy(
                reading.proximity(item.masked), reading.contextual(text), grammar.pick(text), chosen
            ),
        }
    return {"sample_sha256": digest(SAMPLE), "selections": selections}
