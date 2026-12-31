"""Trace reported identities between two archived RR vintages, without assuming fund survival."""

import argparse
import json
from collections import Counter
from decimal import Decimal as D

from . import continuity_inputs as ci
from . import horizon_inputs as hx
from .fund_horizons import protocols
from .sources import digest, require

PLAN = hx.PLAN.with_name("fund_continuity.json")
RESULTS = hx.RESULTS.with_name("fund_continuity.json")


def match(r, target, need_ten):
    pair = r.series, r.cl
    if r.series not in target.all_rows.series:
        return "series_absent"
    if pair not in target.all_rows.pairs:
        return "class_absent"
    if r.cik not in target.all_rows.pairs[pair]:
        return "registrant_mismatch"
    if r.cik not in target.eligible.pairs.get(pair, ()):
        return "no_eligible_scn"
    if r.key not in target.classes:
        return "no_dated_one_year"
    if need_ten and target.classes[r.key].ten is None:
        return "no_ten_in_first_dated"
    return "matched"


def representative(r, target, need_ten):
    other = target.selection.get(r.series)
    if other is None:
        return "series_not_selected"
    if need_ten and other.ten is None:
        return "selected_without_ten"
    if other.cik != r.cik:
        return "different_cik"
    return "exact" if other.cl == r.cl else "different_class"


def band(value):
    for threshold, label in [
        ("0", "below_zero"),
        ("0.1", "0_to_10"),
        ("0.2", "10_to_20"),
        ("0.5", "20_to_50"),
    ]:
        if value < D(threshold):
            return label
    return "50_plus"


def score(seq):
    return {"start": len(seq), "status": dict(Counter(seq))}


def missing_bounds(n, known):
    """What counts are left unidentified under a binary, purely formal convention?"""
    unknown = n - len(known)
    require(
        n > 0 and unknown >= 0 and all(r.ten is not None for r in known),
        "invalid missing denominator",
    )
    out = {"start": n, "known": len(known), "unknown": unknown}
    for cutoff, label in [(D("0.5"), "50pct"), (D(1), "100pct")]:
        hits = sum(r.ten.value >= cutoff for r in known)
        out[label] = {"known_hits": hits, "min_count": hits, "max_count": hits + unknown}
    return out


def label_change(a, b):
    if not a or not b:
        return "both_blank" if not a and not b else ("blank_at_start" if not a else "blank_at_end")
    return "same" if a == b else "different"


def trace(records, target, *, forward):
    rows = [(r, match(r, target, forward), representative(r, target, forward)) for r in records]
    linked = [(r, target.classes[r.key]) for r, k, _ in rows if k == "matched"]
    require(len({r.series for r in records}) == len(rows), "series appeared twice")
    require(
        all(
            k == "matched" and target.selection[r.series].key == r.key
            for r, k, c in rows
            if c == "exact"
        ),
        "inconsistent representative identity",
    )
    out = {
        **score([t for r, t, c in rows]),
        "other_year_representative": dict(Counter(c for r, t, c in rows)),
        "strict_match_by_other_choice": dict(Counter(c for r, t, c in rows if t == "matched")),
        "labels_among_strict": {
            name: dict(Counter(label_change(a.labels[i], b.labels[i]) for a, b in linked))
            for i, name in enumerate(("series", "class", "ticker"))
        },
    }
    if forward:
        out["earlier_one_year"] = {
            g: score([t for r, t, c in rows if band(r.one.value) == g])
            for g in sorted({band(r.one.value) for r in records})
        }
        out["earlier_ten_year"] = {
            str(v).lower(): score([t for r, t, c in rows if (r.ten is not None) == v])
            for v in (False, True)
        }
        out["bounds"] = missing_bounds(len(records), [b for a, b in linked])
    return out


def analyze(early, late):
    earlier = list(early.selection.values())
    later = [x for x in late.selection.values() if x.ten is not None]
    forth = trace(earlier, late, forward=True)
    back = trace(later, early, forward=False)
    require(
        forth["other_year_representative"].get("exact", 0)
        == back["other_year_representative"].get("exact", 0),
        "asymmetric intersection",
    )
    return {
        "scn": {
            name: {"2011_to_2021": ci.compare(a, b), "2021_to_2011": ci.compare(b, a)}
            for name, a, b in (
                ("all", early.all_rows, late.all_rows),
                ("eligible", early.eligible, late.eligible),
            )
        },
        "2010_one_to_2020_ten": forth,
        "2020_ten_to_2010_one": back,
    }


def audit(fetch=False):
    prior = json.loads(hx.RESULTS.read_bytes())
    require(protocols() == prior["spec_digests"], "horizon selection changed")
    early, late = [ci.archive(y, prior, fetch) for y in hx.ARCHIVES]
    return {
        "plan_sha256": digest(PLAN),
        "reference_sha256": digest(hx.RESULTS),
        "interpretation": "Two filing years. Absence of a report is not fund death, zeros or known underperformance. Matches do not establish economic continuity or availability to retail investors.",
        **analyze(early, late),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="If absent, fetch the two fixed RR annual files only."
    )
    args = parser.parse_args()
    saved = json.loads(RESULTS.read_bytes())
    require(
        saved["plan_sha256"] == digest(PLAN) and saved["reference_sha256"] == digest(hx.RESULTS),
        "changed selection plan or archive references",
    )
    require(audit(args.fetch) == saved, "changed class coverage")
    print("Verified two directions of the RR disclosure and identifier coverage audit.")


if __name__ == "__main__":
    main()
