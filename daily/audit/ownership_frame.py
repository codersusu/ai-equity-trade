"""Form 4 feasibility screen. Retain transaction rows without multiplying joint filers."""

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from io import TextIOWrapper
from zipfile import ZipFile

from . import filings, inventory
from .reading_inputs import checked
from .sources import CACHE, MB, REFERENCE, ROOT, SEC, digest, require

PLAN = ROOT / "spec" / "ownership.json"
RULES = ROOT / "spec" / "ownership_selection.json"
FRAME = ROOT / "evidence" / "ownership_frame.json"
CONFIG = json.loads(PLAN.read_bytes())
SELECT = json.loads(RULES.read_bytes())
LO, HI = map(date.fromisoformat, SELECT["period"])
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
ACC = "ACCESSION_NUMBER"
TITLES = {
    prefix + term
    for prefix in ("", "class a ", "class b ")
    for term in ("common stock", "common shares")
}
STAGES = ("table_i", "purchase", "positive_not_swap", "direct", "title", "single_owner", "role")


def stamp(s):
    d, m, y = s.upper().split("-")
    return date(int(y), MONTHS.index(m) + 1, int(d))


def rows(path, table):
    name = table + ".tsv"
    with ZipFile(path) as z:
        require(
            z.namelist().count(name) == 1 and z.getinfo(name).file_size < 100 * MB,
            "check SEC bulk table",
        )
        with z.open(name) as b, TextIOWrapper(b, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE):
                require(
                    None not in row
                    and None not in row.values()
                    and re.fullmatch(r"\d{10}-\d\d-\d{6}", row[ACC]),
                    "malformed ownership record",
                )
                yield row


def owners(paths, accessions):
    result = defaultdict(list)
    for p in paths:
        for r in rows(p, "REPORTINGOWNER"):
            if r[ACC] in accessions:
                result[r[ACC]].append((int(r["RPTOWNERCIK"]), r["RPTOWNER_RELATIONSHIP"]))
    return result


def cohort(paths):
    originals = {}
    amended = {}
    packages = Counter()
    for k in CONFIG["sources"]:
        for r in rows(paths[k], "SUBMISSION"):
            day = stamp(r["FILING_DATE"])
            form = r["DOCUMENT_TYPE"]
            if form == "4" and LO <= day <= HI:
                packages[k] += 1
                require(r[ACC] not in originals, "duplicate initial filing")
                originals[r[ACC]] = r
            elif form == "4/A" and LO <= day <= date(2020, 3, 31):
                require(r[ACC] not in amended, "duplicate amendment")
                amended[r[ACC]] = r
    require(not originals.keys() & amended.keys(), "conflicting form types")
    master, _ = filings.parse_master(
        filings.read_member(paths["edgar_2019q4"], "master.idx", 32 * MB), ("4",)
    )
    index = master["4"]
    shared = originals.keys() & index.keys()
    stats = {
        "master_accessions": len(index),
        "master_rows": sum(len(v) for v in index.values()),
        "packages": dict(packages),
        "primary_documents": len(originals),
        "only_in_master": len(index.keys() - shared),
        "only_in_bulk": len(originals.keys() - shared),
        "filing_date_disagreement": sum(
            stamp(originals[a]["FILING_DATE"]) not in {d for _, d in index[a]} for a in shared
        ),
        "issuer_not_in_master_roles": sum(
            int(originals[a]["ISSUERCIK"]) not in {c for c, _ in index[a]} for a in shared
        ),
    }
    return originals, amended, stats


def normalize(s):
    return " ".join(s.casefold().split())


def stage(r, people):
    if (r["TRANS_FORM_TYPE"], r["TRANS_CODE"], r["TRANS_ACQUIRED_DISP_CD"]) != ("4", "P", "A"):
        return 0
    if not (
        Decimal(r["TRANS_SHARES"] or "0") > 0
        and Decimal(r["TRANS_PRICEPERSHARE"] or "0") > 0
        and r["EQUITY_SWAP_INVOLVED"] in ("0", "false")
    ):
        return 1
    if r["DIRECT_INDIRECT_OWNERSHIP"] != "D":
        return 2
    if normalize(r["SECURITY_TITLE"]) not in TITLES:
        return 3
    if len(people) != 1:
        return 4
    if not ("Director" in people[0][1] or "Officer" in people[0][1]):
        return 5
    return 6


def stages(reports, people, files):
    groups = [Counter() for _ in STAGES]
    chosen = defaultdict(list)
    seen = set()
    for p in files:
        for row in rows(p, "NONDERIV_TRANS"):
            a = row[ACC]
            if a not in reports:
                continue
            key = (a, row["NONDERIV_TRANS_SK"])
            require(key not in seen, "duplicate transaction key")
            seen.add(key)
            last = stage(row, people[a])
            for i in range(last + 1):
                groups[i][a] += 1
            if last == len(STAGES) - 1:
                chosen[a].append(row)
    summary = {}
    for name, g in zip(STAGES, groups, strict=True):
        summary[name] = {
            "lines": sum(g.values()),
            "filings": len(g),
            "issuers": len({int(reports[a]["ISSUERCIK"]) for a in g}),
            "issuer_filing_days": len(
                {(int(reports[a]["ISSUERCIK"]), reports[a]["FILING_DATE"]) for a in g}
            ),
        }
    return dict(chosen), summary


def changes(reports, people, selected, amended):
    possible = defaultdict(set)
    for a in selected:
        possible[
            int(reports[a]["ISSUERCIK"]), people[a][0][0], stamp(reports[a]["FILING_DATE"])
        ].add(a)
    links = Counter()
    matched = Counter()
    for a, r in amended.items():
        d = r["DATE_OF_ORIG_SUB"]
        if not d:
            links["no_original_date"] += 1
            continue
        if not LO <= stamp(d) <= HI:
            links["other_original_date"] += 1
            continue
        if stamp(d) > stamp(r["FILING_DATE"]):
            links["original_in_future"] += 1
            continue
        candidates = set()
        for who, _ in people[a]:
            candidates.update(possible.get((int(r["ISSUERCIK"]), who, stamp(d)), ()))
        links[
            "multiple" if len(candidates) > 1 else "single" if candidates else "no_selected_link"
        ] += 1
        matched.update(candidates)
    return {
        "amendments_through_20200331": len(amended),
        "by_link_to_selected": dict(links),
        "selected_with_possible_amendment": len(matched),
        "selected_with_several_possible_amendments": sum(n > 1 for n in matched.values()),
    }


def terms(notes):
    return {
        k
        for k, phrases in SELECT["markers"].items()
        if any(any(p in n for p in phrases) for n in notes)
    }


def ids(row):
    return {
        f.strip()
        for k, v in row.items()
        if k.endswith("_FN") and v
        for f in v.split(",")
        if f.strip()
    }


def markers(reports, selected, files):
    notes = defaultdict(dict)
    for path in files:
        for r in rows(path, "FOOTNOTES"):
            a = r[ACC]
            if a not in selected:
                continue
            k = r["FOOTNOTE_ID"]
            require(k not in notes[a], "duplicate note ID")
            notes[a][k] = normalize(r["FOOTNOTE_TXT"])
    all_hits = {}
    linked = {}
    measure = Counter()
    for a, items in selected.items():
        refs = set().union(*(ids(r) for r in items))
        all_hits[a] = terms([*notes[a].values(), normalize(reports[a]["REMARKS"])])
        linked[a] = terms([s for k, s in notes[a].items() if k in refs])
        measure["has_footnotes"] += bool(notes[a])
        measure["missing_note_reference"] += bool(refs - notes[a].keys())
        measure["links_any_note"] += bool(refs)
        measure["has_remarks"] += bool(reports[a]["REMARKS"])

    def counts(values):
        return {
            **{k: sum(k in v for v in values) for k in SELECT["markers"]},
            "private_or_financing": sum(bool(v & {"private", "financing"}) for v in values),
            "without_any_marker": sum(not v for v in values),
        }

    return all_hits, {
        "report": counts(all_hits.values()),
        "linked": counts(linked.values()),
        **measure,
    }


def rank(a):
    return hashlib.sha256(f"R1-ownership/2019|{a}".encode()).hexdigest()


def sample(reports, hits):
    pool = sorted(hits, key=rank)
    groups = {}
    for month in (10, 11, 12):
        batch = [a for a in pool if stamp(reports[a]["FILING_DATE"]).month == month]
        groups[f"month_{month}"] = batch[:32]
    used = set().union(*groups.values())
    groups["marked"] = [a for a in pool if a not in used and hits[a] & {"private", "financing"}][
        :24
    ]
    chosen = {}
    for k, accs in groups.items():
        for i, a in enumerate(accs, 1):
            cik = int(reports[a]["ISSUERCIK"])
            chosen[f"{k}_{i:02}"] = {
                "order_sha256": rank(a),
                "filing_url": f"{SEC}/data/{cik}/{a}.txt",
            }
    return chosen


def inputs(src, fetch=False, cache=CACHE):
    require(
        {k: v["url"] for k, v in src.items()} == CONFIG["sources"], "unexpected ownership archive"
    )
    if fetch:
        inventory.fetch_shared("ownership", cache)
    main = json.loads(REFERENCE.read_bytes())["sources"]
    hashes = {}
    paths = {}
    for k in CONFIG["reuse"]:
        hashes[k] = main[k]["sha256"]
        p = cache / "objects" / hashes[k]
        require(inventory.state(p, main[k]) == "verified", f"missing or changed {k}")
        paths[k] = p
    for k, v in src.items():
        paths[k] = checked(v, 20 * MB, fetch, cache)
    return hashes, paths


def frame(src, fetch=False, cache=CACHE):
    hashes, paths = inputs(src, fetch, cache)
    files = [paths[k] for k in CONFIG["sources"]]
    reports, amended, overall = cohort(paths)
    people = owners(files, reports.keys() | amended.keys())
    selected, flow = stages(reports, people, files)
    hits, notes = markers(reports, selected, files)
    plan = {
        "spec_sha256": digest(PLAN),
        "selection_sha256": digest(RULES),
        "primary_sha256": hashes,
        "sources": src,
        "coverage": overall,
        "flow": flow,
        "also_ten_percent_owner": sum("TenPercentOwner" in people[a][0][1] for a in selected),
        "amendment_check": changes(reports, people, selected, amended),
        "text": notes,
        "sample": sample(reports, hits),
    }
    return plan, paths, reports, people, selected, hits
