"""Replay a recorded reading pass, then check against a separate financial filing archive.

No model calls. Prices, event returns, publication-time trades and predictions
are outside this experiment. A numeric tie does not prove a semantic citation.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import combinations

from .filings import read_member
from .reading_inputs import FRAME, PICKS, PLAN, SAMPLE, checked, replay, rules
from .sources import CACHE, MB, ROOT, digest, require, save_json

RESULTS = ROOT / "evidence" / "reading_results.json"
TARGET_DATE = "20190630"
METHODS = ("proximity", "contextual", "assistant")


def build_picks(inputs, records, manifest_path):
    """Serialize selected pointers and short evidence labels, never raw passages."""
    require(set(inputs) == set(records), "missing or extra case")
    picks = {}
    for key, e in inputs.items():
        pointer, reason = records[key]
        require(isinstance(reason, str) and 2 <= len(reason) <= 80, "short evidence label required")
        if pointer is not None:
            require(
                isinstance(pointer, list)
                and len(pointer) == 2
                and pointer[0] in e.amounts
                and type(pointer[1]) is int
                and pointer[1] in {-1, 1},
                "uncited value or invalid sign",
            )
        picks[key] = {
            **rules(e),
            "assistant": pointer,
            "category": reason,
            "masked_sha256": e.digest,
        }
    return {"sample_sha256": digest(manifest_path), "choices": picks}


def check_picks(inputs, recorded, manifest_path):
    facts = {k: (r["assistant"], r["category"]) for k, r in recorded["choices"].items()}
    require(build_picks(inputs, facts, manifest_path) == recorded, "selection or reader drift")


def sub_targets(rows, ciks):
    """Exactly one original quarterly submission per primary CIK, ignoring amendments."""
    by_cik = defaultdict(list)
    for r in rows:
        if r["form"] != "10-Q" or r["period"] != TARGET_DATE:
            continue
        cik = int(r["cik"])
        if cik not in ciks:
            continue
        require("20190701" <= r["filed"] <= "20190930", "wrong quarterly archive")
        by_cik[cik].append((r["adsh"], r["filed"]))
    return dict(by_cik)


def diluted_facts(rows, accessions):
    facts = defaultdict(set)
    for r in rows:
        if r["adsh"] not in accessions:
            continue
        if (
            r["tag"] != "EarningsPerShareDiluted"
            or not r["version"].startswith("us-gaap/")
            or r["ddate"] != TARGET_DATE
            or r["qtrs"] != "1"
            or r["uom"] != "USD"
            or r["segments"]
            or r["coreg"]
            or not r["value"]
        ):
            continue
        v = Decimal(r["value"])
        require(v.is_finite(), "non-finite reference")
        facts[r["adsh"]].add(v)
    return dict(facts)


def labels(ciks, sub, facts):
    result = {}
    for cik in ciks:
        entries = sub.get(cik, [])
        if not entries:
            result[cik] = {"status": "no_matching_10q"}
        elif len(entries) > 1:
            result[cik] = {"status": "multiple_10q"}
        else:
            acc, day = entries[0]
            vals = facts.get(acc, set())
            row = {"10q": acc, "filed": day}
            if not vals:
                row["status"] = "missing_diluted_entity_value"
            elif len(vals) > 1:
                row["status"] = "conflicting_diluted_entity_values"
            else:
                row["status"] = "labelled"
                row["eps_usd"] = str(next(iter(vals)))
            result[cik] = row
    return result


def from_fsd(path, ciks):
    submissions = csv.DictReader(
        read_member(path, "sub.txt", 6 * MB), delimiter="\t", quoting=csv.QUOTE_NONE
    )
    sub = sub_targets(submissions, ciks)
    accessions = {v[0][0] for v in sub.values() if len(v) == 1}

    def matching_lines():
        lines = read_member(path, "num.txt", 650 * MB)
        header = next(lines)
        require(
            header.startswith("adsh\ttag\tversion\tddate\tqtrs\tuom\tsegments\tcoreg\tvalue\t"),
            "new fact schema",
        )
        yield header
        for line in lines:
            if line[:20] in accessions and "\tEarningsPerShareDiluted\t" in line:
                yield line

    rows = csv.DictReader(matching_lines(), delimiter="\t", quoting=csv.QUOTE_NONE)
    return labels(ciks, sub, diluted_facts(rows, accessions))


def quantify(e, pointer):
    if pointer is None:
        return None
    index, sign = pointer
    return e.amounts[index] * sign


def compare_case(e, label, choices):
    row = {"reference": label}
    if label["status"] != "labelled":
        return row
    truth = Decimal(label["eps_usd"])
    row["mentions_matching_magnitude"] = sum(x == abs(truth) for x in e.amounts.values())
    for method in METHODS:
        v = quantify(e, choices[method])
        if v is None:
            row[method] = {"outcome": "abstain"}
        else:
            row[method] = {
                "outcome": "correct" if v == truth else "incorrect",
                "opposite_sign": v * truth < 0,
                "same_magnitude_wrong_sign": v * truth < 0 and abs(v) == abs(truth),
            }
    return row


def fraction(n, d):
    require(0 <= n <= d, "bad count")
    return round(n / d, 6) if d else None


def summary(rows):
    results = {
        "eligible": len(rows),
        "reference_status": dict(Counter(r["reference"]["status"] for r in rows)),
    }
    valid = [r for r in rows if r["reference"]["status"] == "labelled"]
    n = len(valid)
    results["labelled"] = n
    results["no_visible_matching_magnitude"] = sum(
        r["mentions_matching_magnitude"] == 0 for r in valid
    )
    results["several_visible_matching_magnitudes"] = sum(
        r["mentions_matching_magnitude"] > 1 for r in valid
    )
    for method in METHODS:
        dist = Counter(r[method]["outcome"] for r in valid)
        answered = dist["correct"] + dist["incorrect"]
        results[method] = {
            "answered": answered,
            "correct": dist["correct"],
            "incorrect": dist["incorrect"],
            "abstain": dist["abstain"],
            "opposite_sign": sum(r[method].get("opposite_sign", False) for r in valid),
            "same_magnitude_wrong_sign": sum(
                r[method].get("same_magnitude_wrong_sign", False) for r in valid
            ),
            "exact_over_labelled": fraction(dist["correct"], n),
            "coverage": fraction(answered, n),
            "precision_given_answer": fraction(dist["correct"], answered),
        }
    for a, b in combinations(METHODS, 2):
        outcomes = Counter(
            (r[a]["outcome"] == "correct", r[b]["outcome"] == "correct") for r in valid
        )
        results[a + "_vs_" + b] = {
            "both": outcomes[True, True],
            "first_only": outcomes[True, False],
            "second_only": outcomes[False, True],
            "neither": outcomes[False, False],
        }
    return results


def evaluate(manifest, inputs, picks, reference, allow_fetch=False, cache=CACHE):
    require(reference["url"] == PLAN["scoring"]["reference"], "incorrect reference archive")
    path = checked(reference, 140 * MB, allow_fetch, cache)
    recs = manifest["cases"]
    ciks = {recs[k]["filing"]["cik"] for k in inputs}
    require(len(ciks) == len(inputs), "issuer selected more than once")
    refs = from_fsd(path, ciks)
    cases = {}
    for key, e in inputs.items():
        c = recs[key]["filing"]
        cases[key] = compare_case(e, refs[c["cik"]], picks["choices"][key])
    splits = {
        d: summary([r for k, r in cases.items() if recs[k]["filing"]["filed"] == d])
        for d in FRAME["dates"]
    }
    return {
        "reference_archive": reference,
        "sample_sha256": digest(SAMPLE),
        "picks_sha256": digest(PICKS),
        "cases": cases,
        "by_date": splits,
        "pooled": summary(list(cases.values())),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="download only missing archived inputs"
    )
    parser.add_argument(
        "--packet",
        action="store_true",
        help="print masked excerpts, no picks, scores or reference archive",
    )
    args = parser.parse_args()
    manifest = json.loads(SAMPLE.read_bytes())
    inputs = replay(manifest, args.fetch)
    if args.packet:
        for k, e in inputs.items():
            print(k, e.masked, sep="\n")
        return
    picks = json.loads(PICKS.read_bytes())
    check_picks(inputs, picks, SAMPLE)
    saved = json.loads(RESULTS.read_bytes())
    result = evaluate(manifest, inputs, picks, saved["reference_archive"], args.fetch)
    save_json(CACHE / "reading_results.json", result)
    require(result == saved, "reference scores differ")
    print(json.dumps(result["pooled"], indent=2))
    print("Citations and reference scores reproduced. The model was not called again.")


if __name__ == "__main__":
    main()
