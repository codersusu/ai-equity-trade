"""Replay a post-score review without changing the original EPS predictions or scores.

The manual classifications are evidence judgments, not model calls. The program
checks each token's location, the existing signed scores, and the reported totals.
It cannot verify semantic judgments on its own. Use --inspect on local documents.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from decimal import Decimal

from . import citation_location, inventory, reading, reading_score, replication_frame
from .cadence import MODES
from .reading_inputs import checked
from .sources import MB, ROOT, digest, require

PLAN = ROOT / "spec/reading_provenance.json"
NOTES = ROOT / "evidence/citation_judgments.json"
OUTPUT = ROOT / "evidence/reading_provenance.json"
SIZES = {"reading": (29, 53), "replication": (43, 86)}
SUPPORTED = {"supported_table", "supported_prose"}


def cases():
    pilot_clock = inventory.read("reading_clock")["cases"]
    for name in SIZES:
        pilot = name == "reading"
        scores = inventory.read(name + "_results")["cases"]
        picks = inventory.read(name + "_picks")["choices" if pilot else "selections"]
        sample = inventory.read(name + "_sample")
        for key, row in sorted(scores.items()):
            ref = row["reference"]
            if ref["status"] != "labelled":
                continue
            if pilot:
                case = "P" + key
                meta = sample["cases"][key]["exhibit"]
                truth = Decimal(ref["eps_usd"])
                methods = reading_score.METHODS
                right = {m: row[m]["outcome"] == "correct" for m in methods}
                time = {f: pilot_clock[key]["timing"]["23:30_" + f] for f in MODES}
            else:
                case = "R" + key
                meta = sample["sources"][key + "_exhibit"]
                truth = Decimal(ref["value"])
                methods = replication_frame.ROUTES
                right = {m: row["answers"][m] == "correct" for m in methods}
                time = {f: row["clock"]["0"][f]["order"] for f in MODES}
            yield name, case, meta, picks[key], right, truth, time


def validate(meta, pick, numeric, truth, notes, allowed):
    source = checked(meta, 32 * MB).read_bytes()
    packet = reading.excerpt(source)
    require(packet.digest == pick["masked_sha256"], "different masked excerpt")
    used = {pick[m][0] for m in numeric if pick[m] is not None}
    require(used == set(notes), "extra or missing citations")
    doc = citation_location.map_tokens(source)
    for token, z in notes.items():
        require(token in packet.amounts and doc.markers[token] == z["position"], "citation moved")
        require(
            z["status"] in allowed and re.fullmatch(r"[a-z_]{3,48}", z["note"]), "invalid review"
        )
        if z["status"] == "supported_table":
            require(doc.markers[token]["cell"] is not None and doc.header(token), "unmapped cell")
    for m, ok in numeric.items():
        require(ok == (reading_score.quantify(packet, pick[m]) == truth), "signed score changed")
    return doc


def assess(pick, numeric, notes):
    out = {}
    for m, ok in numeric.items():
        if pick[m] is None:
            out[m] = "abstain"
            continue
        category = notes[pick[m][0]]["status"]
        if not ok:
            out[m] = "wrong_value_at_supported_location" if category in SUPPORTED else "wrong_value"
        else:
            out[m] = "supported_exact" if category in SUPPORTED else "exact_" + category
    return out


def group(items, methods):
    out = {"n": len(items), "methods": {}}

    def correct(row, m):
        return row[m] == "supported_exact"

    for m in methods:
        counts = Counter(r[m] for r in items)
        out["methods"][m] = {
            "exact": sum(n for label, n in counts.items() if label.startswith("exact_"))
            + counts["supported_exact"],
            "supported_exact": counts["supported_exact"],
            "extra_supported_vs_proximity": sum(
                correct(r, m) and not correct(r, "proximity") for r in items
            ),
            "lost_supported_vs_proximity": sum(
                not correct(r, m) and correct(r, "proximity") for r in items
            ),
            "categories": dict(counts),
        }
    # Post-hoc diagnostic after reading the marginal scores. Not an implementable
    # rule. Give the two lookups a perfect ex post choice to gauge shared failures.
    if items and {"assistant", "contextual", "proximity"} <= set(methods):
        oracle = {}
        for name in ("numeric", "location_supported"):

            def passes(v, name=name):
                return v == "supported_exact" or (name == "numeric" and v.startswith("exact_"))

            machine = {
                j for j, x in enumerate(items) if passes(x["proximity"]) or passes(x["contextual"])
            }
            assistant = {j for j, x in enumerate(items) if passes(x["assistant"])}
            oracle[name] = {
                "either_rule": len(machine),
                "ai_only": len(assistant - machine),
                "rule_only": len(machine - assistant),
                "both": len(machine & assistant),
            }
        out["post_hoc_impossible_perfect_rule_choice"] = oracle
    return out


def audit(inspect=None):
    comments = json.loads(NOTES.read_bytes())
    allowed = set(json.loads(PLAN.read_bytes())["codes"])
    result = {
        "scope": "Review of selected locations AFTER both score tables. All labels and original decisions unchanged. Manual context, not independent review or economic value.",
        "plan_sha256": digest(PLAN),
        "review_sha256": digest(NOTES),
        "input_sha256": {
            name: digest(ROOT / "evidence" / (name + ".json"))
            for name in ["reading_clock"]
            + [a + "_" + b for a in SIZES for b in ("picks", "sample", "results")]
        },
    }
    out = {k: {} for k in SIZES}
    times = {}
    agreements = []
    for name, case, meta, pick, numeric, truth, time in cases():
        if inspect and inspect[0] != case:
            continue
        doc = validate(meta, pick, numeric, truth, comments[case], allowed)
        if inspect:
            token = inspect[1]
            require(token in comments[case], "unreviewed token")
            print("Local untrusted exhibit, amounts masked. Headings plus the selected context:")
            for n, row in doc.header(token):
                print(n, row)
            print(doc.context(token, 480, 320))
            print(case, token, comments[case][token], meta["url"])
            return
        evaluation = assess(pick, numeric, comments[case])
        out[name][case] = evaluation
        times[case] = time
        if name == "replication" and not pick["conditional_call"]:
            agreements.append(evaluation)
    require(not inspect, "unknown case")
    require(set(comments) == set(times), "incomplete review")
    for name, data in out.items():
        n = sum(len(comments[k]) for k in data)
        require((len(data), n) == SIZES[name], "changed label count or pointer set")
        methods = sorted(next(iter(data.values())))
        result[name] = {
            "distinct_positions": n,
            "judgments": dict(Counter(z["status"] for k in data for z in comments[k].values())),
            "all": group(list(data.values()), methods),
            "early": {
                f: group([v for k, v in data.items() if times[k][f] == "8k_first"], methods)
                for f in MODES
            },
            "cases": data,
        }
        if name == "replication":
            result[name]["same_automatic_pointer_and_sign"] = group(agreements, methods)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--inspect", nargs=2, metavar=("CASE", "TOKEN"), help="e.g. RA02 005 or PB05 154"
    )
    opt = parser.parse_args()
    saved = json.loads(OUTPUT.read_bytes())
    result = audit(opt.inspect)
    if opt.inspect is None:
        require(saved == result, "changed location, score or judgment")
        print(
            "Verified 139 selected positions in the two EPS trials and reproduced the manual review counts."
        )


if __name__ == "__main__":
    main()
