"""Replay a synthetic filing history and annual label boundary. Only invented payloads."""

import hashlib
import json
from dataclasses import replace
from datetime import datetime, time, timedelta
from itertools import permutations

from . import asof, design
from .sources import ROOT, digest, require

PLAN = ROOT / "spec/asof_fixture.json"
RESULT = ROOT / "evidence/asof_fixture.json"
parse = datetime.fromisoformat


def fixture(spec):
    key = asof.Field("test", "stable-1", "example", parse(spec["period_end"]))
    blobs = {}
    rows = []
    for number, released, received, ready, value in spec["records"]:
        sha = None
        if value is not None:
            data = value.encode("ascii")
            sha = hashlib.sha256(data).hexdigest()
            blobs[sha] = data
        rows.append(asof.Revision(key, number, parse(released), parse(received), parse(ready), sha))
    return key, rows, blobs


def cuts(spec, key, rows, blobs):
    output = []
    checked = total_reads = 0
    for day, status, expected in spec["cuts"]:
        clock = datetime.combine(parse(day).date(), time(23, 30), asof.NY)
        for group in permutations(rows):
            reads = []

            def read(sha, seen=reads):
                seen.append(sha)
                return blobs[sha]

            obs = asof.feature(group, key, clock, read)
            text = obs.payload.decode("ascii") if obs.payload is not None else None
            require((obs.status, text) == (status, expected), "unexpected result for " + day)
            require(len(reads) == int(status == "available"), "unexpected payload read")
            checked += 1
            total_reads += len(reads)
        output.append(
            {
                "decision": clock.isoformat(),
                "utc": asof.instant(clock).isoformat(),
                "status": status,
                "value": expected,
            }
        )
    return {"cuts": output, "metadata_order_checks": checked, "payload_reads": total_reads}


def perturb(key, rows, blobs):
    """Change later unseen revisions to a payload that must never be accessed."""
    point = parse("2010-11-02T03:30:00+00:00")
    fake = hashlib.sha256(b"unseen").hexdigest()
    changed = [replace(r, content_sha256=fake) if r.received > point else r for r in rows]
    original = asof.feature(rows, key, point, blobs.__getitem__)
    altered = asof.feature(changed, key, point, blobs.__getitem__)
    require(original == altered and original.payload == b"95", "future data influenced the feature")
    return {
        "unseen_metadata_changed": sum(x != y for x, y in zip(rows, changed, strict=True)),
        "feature_unchanged": True,
    }


def boundary():
    cases = {}
    payload = b"synthetic-label"
    sha = hashlib.sha256(payload).hexdigest()
    cutoff = parse("2012-01-01T05:00:00Z")
    predicted = parse("2011-12-01T19:00:00Z")
    end = parse("2011-12-19T21:00:00Z")
    purge = parse("2011-12-23T21:00:00Z")
    micro = timedelta(microseconds=1)
    tests = (
        ("ready_before_fit", end, cutoff - micro, "available"),
        ("ready_at_fit", end, cutoff, "pending"),
        ("ready_after_fit", end, cutoff + micro, "pending"),
        ("ends_at_purge", purge, cutoff - micro, "purged"),
        ("crosses_fold", cutoff + micro, cutoff + 2 * micro, "purged"),
    )
    for name, effective, ready, expected in tests:
        field = asof.Field("test", "stable-1", "outcome", effective)
        record = asof.Revision(field, 1, effective, effective, ready, sha)
        reads = []

        def read(token, seen=reads):
            seen.append(token)
            return payload

        got = asof.label(
            [record],
            field,
            read,
            predicted=predicted,
            fit=cutoff,
            purge_from=purge,
            validation_year=2012,
        )
        require(
            got.status == expected and len(reads) == int(expected == "available"),
            "boundary mismatch",
        )
        cases[name] = {"status": got.status, "reads": len(reads)}
    return cases


def audit():
    sample = json.loads(PLAN.read_bytes())["example"]
    key, rows, blobs = fixture(sample)
    denied = []

    def forbidden(_):
        raise AssertionError("accessed restricted payload")

    for year in range(2022, 2027):
        try:
            asof.feature(rows, key, datetime(year, 1, 1, tzinfo=asof.NY), forbidden)
        except ValueError as ex:
            if "decision outside" not in str(ex):
                raise
            denied.append(year)
    require(denied == list(range(2022, 2027)), "outside date not blocked")
    return {
        "plan_sha256": digest(PLAN),
        "proposal_sha256": digest(design.DRAFT),
        **cuts(sample, key, rows, blobs),
        **perturb(key, rows, blobs),
        "label_cases": boundary(),
        "denied_decision_years": denied,
    }


if __name__ == "__main__":
    require(audit() == json.loads(RESULT.read_bytes()), "synthetic observation checks changed")
    print(
        "Verified synthetic version ordering, as-of decisions, restricted dates and training cuts."
    )
