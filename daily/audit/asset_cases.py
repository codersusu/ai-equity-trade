"""Fixed additional cross-check for the precise dates behind coarse SEC labels."""

import hashlib
import json
from collections import defaultdict

from . import asset_frame as af
from . import asset_growth as ag
from .reading_inputs import checked
from .sources import MB, REFERENCE, ROOT, require

PLAN = ROOT / "spec/asset_dates.json"
REPORT = ROOT / "evidence/asset_dates.json"
READINGS = ROOT / "evidence/asset_readings.json"
LIMITS = {"positive": 20, "at_or_above_total": 2, "zero": 6, "unavailable": 6}


def select(filings, previous, salt):
    original = {a: {**v, "document": True, "sample": "original"} for a, v in previous.items()}
    pool = defaultdict(list)
    for r in filings.values():
        acc = r["adsh"]
        group = ag.lease(r, "prior_")
        if not ag.valid(r) or acc in original or group not in LIMITS:
            continue
        key = hashlib.sha256((salt + acc).encode()).hexdigest()
        pool[group].append((key, acc, r))
    cases = original.copy()
    for group, n in LIMITS.items():
        for i, (key, acc, r) in enumerate(sorted(pool[group])[:n]):
            require(acc not in cases, "review repeated")
            cases[acc] = {
                "sample": "additional",
                "group": group,
                "digest": key,
                "year": 2019,
                "cik": r["cik"],
                "accepted": r["accepted"].isoformat(),
                "document": i < 2,
                "amounts": {
                    p + tag: None if r[p + tag] is None else format(r[p + tag], "f")
                    for tag in af.TAGS
                    for p in ("", "prior_")
                },
            }
    return {k: len(pool[k]) for k in LIMITS}, cases


def split_explicit(rows):
    # Added after seeing the date checks. Keep the original aggregate report immutable.
    pairs = [ag.compare(r, None) for r in rows.values() if ag.valid(r)]
    output = {}
    for status in ("zero", "positive"):
        xs = [x for x in pairs if x["previous_line"] == status and x["symmetric"] is not None]
        output[status] = {
            "ending_only": ag.differences(xs, "endpoint"),
            "two_lines": ag.differences(xs, "symmetric"),
        }
    return output


def sample(fetch=False):
    first = json.loads(af.REPORT.read_bytes())
    original = first["review"]["accessions"]
    plan = json.loads(PLAN.read_bytes())
    key = af.SHARED[2020]
    meta = json.loads(REFERENCE.read_bytes())["sources"][key]
    require(
        meta["url"] == af.BASE + "2020q1.zip" and first["primary_sha256"][key] == meta["sha256"],
        "wrong annual source",
    )
    require(plan["limits"] == LIMITS and len(original) <= 16, "case limits changed")
    path = checked(meta, 150 * MB, fetch)
    _, rows = af.load(path, 2019)
    sizes, picks = select(rows, original, plan["salt"])
    return {key: meta["sha256"]}, sizes, picks, split_explicit(rows)
