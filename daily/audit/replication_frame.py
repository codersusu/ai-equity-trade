"""Two additional Q2 seasons. Masked portal to the fixed, untrusted SEC exhibits.

No parsing of quarterly metadata here. Keep pilot choices and rules untouched.
"""

import hashlib
import json
import re
import time
from collections import Counter

from . import filings, reading
from . import reading_inputs as pilot
from .sources import CACHE, MB, ROOT, digest, filing_index, require

PLAN = ROOT / "spec" / "reading_replication.json"
SAMPLE = ROOT / "evidence" / "replication_sample.json"
PICKS = ROOT / "evidence" / "replication_picks.json"
REPORT = ROOT / "evidence" / "replication_results.json"
MASTERS = {
    y: f"https://www.sec.gov/Archives/edgar/full-index/{y}/QTR3/master.zip" for y in (2017, 2020)
}
FRAME = json.loads(PLAN.read_bytes())["frame"]
ROUTES = ("proximity", "contextual", "assistant", "agreed_else_assistant")
TOKEN_YEAR = re.compile(r"(?<![\w@])(?:19|20)\d{2}(?![\w@])|\b2Q\d{2}\b", re.IGNORECASE)


def align_period(masked, year):
    require(year in MASTERS, "season outside protocol")

    def replace(m):
        label = m[0]
        if label[1].lower() == "q":
            if int(label[2:]) == year % 100:
                return label[:2] + "19"
            return label[:2] + "00" if label[2:] == "19" else label
        y = int(label)
        return "2019" if y == year else "2018" if y == year - 1 else "2000"

    aligned = TOKEN_YEAR.sub(replace, masked)
    require(
        len(aligned) == len(masked)
        and reading.TOKEN.findall(aligned) == reading.TOKEN.findall(masked),
        "token altered in period adjustment",
    )
    return aligned


def selectors(masked, year, pointer):
    simple = reading.proximity(masked)
    context = reading.contextual(align_period(masked, year))
    need_call = not (simple is not None and simple == context)
    selected = (simple, context, pointer, pointer if need_call else simple)
    return {
        m: list(p) if p is not None else None for m, p in zip(ROUTES, selected, strict=True)
    } | {
        "conditional_call": need_call,
    }


def seal(inputs, answers, sample):
    require(set(inputs) == set(answers), "different set of cases")
    out = {}
    for key, ev in sorted(inputs.items()):
        pointer, reason = answers[key]
        require(re.fullmatch(r"[a-z0-9_]{2,64}", reason), "use short evidence type")
        if pointer is not None:
            require(
                isinstance(pointer, list)
                and len(pointer) == 2
                and pointer[0] in ev.amounts
                and type(pointer[1]) is int
                and pointer[1] in {-1, 1},
                "invalid evidence reference",
            )
        year = int(sample["cases"][key]["filed"][:4])
        out[key] = {
            "masked_sha256": ev.digest,
            "category": reason,
            **selectors(ev.masked, year, pointer),
        }
    return {"sample_sha256": digest(SAMPLE), "selections": out}


def eligible(archives, excluded):
    seen = set(excluded)
    chosen = {}
    counts = {}
    for j, d in enumerate(FRAME["dates"]):
        day = archives[int(d[:4])]
        pool = []
        for acc, row in day.items():
            if len(row) != 1:
                continue
            cik, filed = next(iter(row))
            if filed.isoformat() != d:
                continue
            key = f"{FRAME['salt']}|{acc}".encode("ascii")
            pool.append((hashlib.sha256(key).hexdigest(), acc, cik))
        flags = Counter(single_cik=len(pool))
        for order, acc, cik in sorted(pool):
            if cik in seen:
                flags["skip_pilot" if cik in excluded else "skip_repeat"] += 1
                continue
            flags["chosen"] += 1
            identifier = f"{chr(65 + j)}{flags['chosen']:02}"
            chosen[identifier] = {"cik": cik, "accession": acc, "filed": d, "order_sha256": order}
            seen.add(cik)
            if flags["chosen"] == FRAME["n_each"]:
                break
        counts[d] = dict(flags)
    return counts, chosen


class Archive:
    """Replay only the sealed addresses, resolving them again from the index."""

    def __init__(self, rows, fetch=False):
        self.rows = rows
        self.fetch = fetch
        self.used = set()

    def locate(self, name, url, limit):
        require(name in self.rows, "missing metadata: " + name)
        row = self.rows[name]
        self.used.add(name)
        allowed = {url}
        if url.endswith("-index.html"):
            allowed.add(url[:-1])
        require(row["url"] in allowed, "different EDGAR URL")
        if "unavailable" in row:
            require(bool(row["unavailable"]) and "sha256" not in row, "missing failure information")
            return None
        require(re.fullmatch(r"[a-f0-9]{64}", row["sha256"]), "bad archive key")
        if self.fetch and not (CACHE / "objects" / row["sha256"]).exists():
            time.sleep(1.15)
        return pilot.checked(row, limit, self.fetch)


def sample(archive):
    masters = {}
    for year, url in MASTERS.items():
        path = archive.locate(str(year), url, 20 * MB)
        require(path is not None, "missing quarterly directory")
        master, _ = filings.parse_master(filings.read_member(path, "master.idx", 64 * MB), ["8-K"])
        masters[year] = master["8-K"]
    old = json.loads(pilot.SAMPLE.read_bytes())
    exclude = {case["filing"]["cik"] for case in old["cases"].values()}
    require(len(exclude) == 64, "pilot issuer list changed")
    counts, rows = eligible(masters, exclude)
    packets = {}
    for key, row in sorted(rows.items()):
        url = filing_index(row["cik"], row["accession"])
        page = archive.locate(key + "_index", url, 2 * MB)
        if page is None:
            row["status"] = "missing_index"
            continue
        row["status"], ex = pilot.attachment(page.read_bytes(), row)
        if not ex:
            continue
        material = archive.locate(key + "_exhibit", ex, 12 * MB)
        if material is None:
            row["status"] = "missing_exhibit"
            continue
        ev = reading.excerpt(material.read_bytes())
        row["masked_sha256"] = ev.digest
        packets[key] = ev
    return {
        "spec_sha256": digest(PLAN),
        "pilot_issuers_sha256": digest(pilot.SAMPLE),
        "mask_and_rules_sha256": digest(reading.CODE),
        "frame_sha256": digest(ROOT / "audit" / "replication_frame.py"),
        "flow": dict(Counter(r["status"] for r in rows.values())),
        "frame": counts,
        "cases": rows,
        "sources": archive.rows,
    }, packets


def replay(fetch=False):
    saved = json.loads(SAMPLE.read_bytes())
    archive = Archive(saved["sources"], fetch)
    observed, packets = sample(archive)
    require(saved == observed and set(archive.rows) == archive.used, "replication frame differs")
    return saved, packets
