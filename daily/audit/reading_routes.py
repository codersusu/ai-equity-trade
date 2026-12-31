"""Verify precommitted 8-K reading and routing choices. No model or price request."""

import argparse
import json
from collections import Counter, defaultdict
from datetime import date, time
from decimal import Decimal

from . import cadence, filings, reading_clock
from . import reading_crosscheck as xml
from . import replication as ref
from . import route_frame as frame
from .reading_inputs import checked
from .reading_score import quantify
from .sources import MB, REFERENCE, URLS, digest, require

ERRORS = ("wrong_other", "wrong_sign")
ORDER = ("8k_first", "tie", "10q_first", "unknown")


def tally(rows):
    out = {}
    for method in frame.ROUTES:
        counts = Counter(c["answers"][method] for c in rows)
        require(not (set(counts) - {"correct", "abstain", *ERRORS}), "unknown score")
        counts_out = {k: counts[k] for k in ("correct", "abstain", *ERRORS)}
        counts_out["answered"] = len(rows) - counts["abstain"]
        out[method] = counts_out
    return {"n": len(rows), "methods": out}


def paired(rows):
    """Show substitutions, not just the net changes."""
    out = Counter()
    for c in rows:
        a, b = c["answers"]["assistant"], c["answers"]["fallback"]
        out["right_gained"] += a != "correct" and b == "correct"
        out["right_lost"] += a == "correct" and b != "correct"
        out["error_avoided"] += a in ERRORS and b not in ERRORS
        out["new_error"] += a not in ERRORS and b in ERRORS
        out["changed_wrong_choice"] += a in ERRORS and b in ERRORS and not c["same_citation"]
    return {
        k: out[k]
        for k in (
            "right_gained",
            "right_lost",
            "error_avoided",
            "new_error",
            "changed_wrong_choice",
        )
    }


def costs(rows):
    use = {
        "proximity": lambda _: False,
        "contextual": lambda _: False,
        "grammar": lambda _: False,
        "assistant": lambda _: True,
        "fallback": lambda r: not r["grammar_answer"],
        "confirmed": lambda r: r["grammar_answer"],
    }
    out = {}
    for k in frame.ROUTES:
        selected = [c for c in rows if use[k](c)]
        out[k] = {
            "logical_calls": len(selected),
            "masked_characters": sum(c["characters"] for c in selected),
        }
    return out


def timing(rows, lag, mode):
    keys = Counter(c["clock"][lag][mode]["order"] for c in rows)
    require(set(keys) <= set(ORDER), "invalid order")
    early = [c for c in rows if c["clock"][lag][mode]["order"] == "8k_first"]
    # The union would need hindsight. It is an upper bound on the three fixed citations.
    union = [c for c in early if any(c["answers"][m] == "correct" for m in frame.ROUTES[:3])]
    return {
        "order": {k: keys[k] for k in ORDER},
        "eligible_early": tally(early),
        "correct_by_any_fixed": len(union),
        "assistant_only": sum(
            c["answers"]["assistant"] == "correct" and c not in union for c in early
        ),
        "fixed_only": sum(c["answers"]["assistant"] != "correct" for c in union),
    }


def summarize(cases):
    eligible = list(cases.values())
    rows = [r for r in eligible if r["reference"]["status"] == "labelled"]
    return {
        "eligible": len(eligible),
        "reference_status": dict(Counter(r["reference"]["status"] for r in eligible)),
        "costs_including_unlabelled": costs(eligible),
        "repeated_magnitudes": sum(c["matches_in_text"] > 1 for c in rows),
        "no_matching_magnitude": sum(c["matches_in_text"] == 0 for c in rows),
        "all": tally(rows),
        "fallback_vs_assistant": paired(rows),
        "loss": tally([c for c in rows if Decimal(c["reference"]["value"]) < 0]),
        "nonloss": tally([c for c in rows if Decimal(c["reference"]["value"]) >= 0]),
        "joint_only": tally([c for c in rows if c["reference"]["source_tag"] == "joint"]),
        "shifted_end": tally([c for c in rows if not c["reference"]["end"].endswith("-06-30")]),
        "by_season": {
            str(year): tally([c for c in rows if c["season"] == year]) for year in frame.MASTERS
        },
        "timing": {
            lag: {mode: timing(rows, lag, mode) for mode in cadence.MODES} for lag in ("0", "60")
        },
    }


def outcomes(packet, methods, reference):
    truth = Decimal(reference["value"])
    return {
        "matches_in_text": sum(x == abs(truth) for x in packet.amounts.values()),
        "answers": {k: ref.compare(quantify(packet, methods[k]), truth) for k in frame.ROUTES},
    }


def evaluate(study, packets, choices, archive, fetch=False):
    candidates = defaultdict(list)
    for year, url in frame.MASTERS.items():
        meta = study["sources"][str(year)]
        require(meta["url"] == url, "wrong 10-Q directory")
        master, _ = filings.parse_master(
            filings.read_member(checked(meta, 20 * MB), "master.idx", 64 * MB), ["10-Q"]
        )
        for acc, filers in master["10-Q"].items():
            for cik, d in filers:
                require(d.year == year and 7 <= d.month <= 9, "10-Q outside quarter")
                candidates[year, cik].append((acc, d))
    cal = json.loads(REFERENCE.read_bytes())["sources"]["cal_XNYS"]
    require(cal["url"] == URLS["cal_XNYS"], "expected US trading calendar")
    days, _ = cadence.read_calendar(checked(cal, 12 * MB, fetch))
    series = reading_clock.timeline(days, time(23, 30))
    results = {}
    for k, ev in sorted(packets.items()):
        row = study["cases"][k]
        filing = date.fromisoformat(row["filed"])
        result = ref.lookup(row, candidates[filing.year, row["cik"]], archive, k)
        path = checked(study["sources"][k + "_index"], 2 * MB)
        acc = row["accession"]
        require(filings.index_date(path, acc, "Filing Date") == filing, "8-K date mismatch")
        received = filings.accepted(path, acc)
        methods = choices[k]["citations"]
        case = {
            "season": filing.year,
            "accepted_et": received.isoformat(),
            "reference": result,
            "characters": len(ev.masked),
            "grammar_answer": methods["grammar"] is not None,
            "same_citation": methods["grammar"] is not None
            and methods["grammar"] == methods["assistant"],
        }
        if result["status"] == "labelled":
            case.update(outcomes(ev, methods, result))
            first = xml.with_floor(received, filing)
            second = xml.with_floor(
                filings.accepted(checked(archive.rows[k + "_10q"], 2 * MB), result["accession"]),
                date.fromisoformat(result["filed"]),
            )
            case["clock"] = ref.order(first, second, series)
        results[k] = case
    return results, cal["sha256"]


def report(study, packets, archive, fetch=False):
    old = json.loads(frame.PICKS.read_bytes())
    answers = {
        k: (r["citations"]["assistant"], r["category"]) for k, r in old["selections"].items()
    }
    require(old == frame.seal(study, packets, answers), "citations changed")
    observations, calendar = evaluate(study, packets, old["selections"], archive, fetch)
    require(set(archive.rows) == archive.used, "missing or extra labels")
    return {
        "picks_sha256": digest(frame.PICKS),
        "calendar_sha256": calendar,
        "scope": "Two new Q2 cohorts. Counts of correct signed values, not verified positions. Logical assistant requests, not observed API charges. Potential lead vs 10-Q only. No prices or trading.",
        "sources": archive.rows,
        "cases": observations,
        "summary": summarize(observations),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fetch", action="store_true", help="retrieve missing fixed inputs")
    args = cli.parse_args()
    saved = json.loads(frame.REPORT.read_bytes())
    study, packets = frame.replay(args.fetch)
    archive = frame.other.Archive(saved["sources"], args.fetch)
    require(saved == report(study, packets, archive, args.fetch), "different routing score")
    print("Verified sealed EPS decisions, six routes and clock comparisons in two new seasons.")


if __name__ == "__main__":
    main()
