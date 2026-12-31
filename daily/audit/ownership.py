"""Replay a public Form 4 case study. Manual reading labels are inputs, not predictions."""

import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import datetime

from . import ownership_clock as clock
from . import ownership_frame as screening
from . import ownership_reports as original
from .reading_inputs import checked
from .sources import CACHE, MB, ROOT, digest, require

CUTOFF = ROOT / "spec" / "ownership_cutoff.json"
REVIEW = ROOT / "spec" / "ownership_review.json"
LABELS = ROOT / "evidence" / "ownership_readings.json"
RESULT = ROOT / "evidence" / "ownership.json"
CLASSES = {"unclear", "private", "offering", "plan", "market", "other", "mixed"}


def review(row, notes, refs):
    name = row["class"]
    key = row["reference"]
    require(name in CLASSES and re.fullmatch(r"[a-z0-9_]+", row["reason"]), "check review label")
    if key == "-":
        require(not notes and name == "unclear", "notes not inspected")
    else:
        require(key in notes and notes[key], "missing supporting note or remark")
        if name != "unclear":
            require(key == "remarks" or key in refs, "not linked to a qualifying transaction")
    return name


def by_group(records):
    classes = Counter()
    match = Counter()
    times = Counter()
    routes = defaultdict(Counter)
    details = Counter()
    for r in records:
        name = r["reading"]
        classes[name] += 1
        match.update(r["checks"])
        times.update({k: v for k, v in r["timing"].items() if isinstance(v, bool)})
        marker = "marked" if r["financing_or_private"] else "not_marked"
        routes[marker][name] += 1
        details["has_notes_or_remarks"] += r["notes_present"]
        details["has_qualifying_link"] += r["linked"]
    return {
        "n": len(records),
        "class_evidence": dict(classes),
        "cross_checks": {k: int(v) for k, v in match.items()},
        "edgar_accepted": {k: int(v) for k, v in times.items()},
        "established_markers_vs_review": {k: dict(v) for k, v in routes.items()},
        "context": dict(details),
    }


def audit(src, fetch=False, cache=CACHE):
    frame = json.loads(screening.FRAME.read_bytes())
    observed, p, reports, people, selected, hits = screening.frame(frame["sources"], fetch, cache)
    require(frame == observed, "ownership sample changed")
    summary = clock.audit_clock(p, reports, people, selected)
    sample = frame["sample"]
    labels = json.loads(LABELS.read_bytes())
    require(sample.keys() == labels.keys() == src.keys(), "sample incomplete")
    require(all(v["url"] == sample[k]["filing_url"] for k, v in src.items()), "wrong filing set")
    wanted = {r["filing_url"].rsplit("/", 1)[1][:-4]: k for k, r in sample.items()}
    require(len(wanted) == len(sample), "duplicate selected accession")
    lines = defaultdict(list)
    for code in screening.CONFIG["sources"]:
        for row in screening.rows(p[code], "NONDERIV_TRANS"):
            if row[screening.ACC] in wanted:
                lines[row[screening.ACC]].append(row)
    calendar = clock.dates(p)
    records = {}
    events = defaultdict(list)
    for a, k in wanted.items():
        path = checked(src[k], 2 * MB, fetch, cache)
        fields, timing, flags, refs, notes = original.crosscheck(
            path.read_bytes(), reports[a], people[a], lines[a], hits[a], calendar
        )
        key = "additional_marked" if k.startswith("marked_") else "monthly_sample"
        events[key].append(
            (
                screening.stamp(reports[a]["FILING_DATE"]),
                datetime.fromisoformat(timing["accepted_et"]),
            )
        )
        records[k] = {
            "checks": fields,
            "timing": timing,
            "notes_present": bool(notes),
            "linked": bool(refs),
            "financing_or_private": bool(flags & {"private", "financing"}),
            "reading": review(labels[k], notes, refs),
        }
    return {
        "frame_sha256": digest(screening.FRAME),
        "review_spec_sha256": digest(REVIEW),
        "labels_sha256": digest(LABELS),
        "sources": src,
        "timing": summary,
        "review": {
            name: by_group([r for k, r in records.items() if k.startswith(prefix)])
            for name, prefix in (("monthly_sample", "month_"), ("additional_marked", "marked_"))
        },
        "cutoff_sha256": digest(CUTOFF),
        "cutoffs": {k: clock.cutoffs(list(calendar), obs) for k, obs in events.items()},
        "cases": records,
        "scope": "Accessions, not people, trades or independent signals. Narrative labels require manual judgment. No order, performance, deadline ruling or same-day availability inferred.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="retrieve missing fixed public archives and submissions",
    )
    args = parser.parse_args()
    saved = json.loads(RESULT.read_bytes())
    require(audit(saved["sources"], args.fetch) == saved, "ownership check differs")
    print(
        "Verified the Form 4 screen, scheduled decision dates and evidence links. Reading labels are manual."
    )


if __name__ == "__main__":
    main()
