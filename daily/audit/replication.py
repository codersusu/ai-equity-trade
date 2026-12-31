"""Verify the frozen 2017 and 2020 masked-exhibit replication.

Never predict a security return, call a model or republish full source text.
"""

import argparse
import json
from collections import Counter, defaultdict
from datetime import date, time, timedelta
from decimal import Decimal

from . import cadence, filings, reading_clock
from . import reading_crosscheck as xml
from . import replication_frame as frame
from .reading_inputs import checked
from .reading_score import quantify
from .sources import MB, REFERENCE, URLS, digest, filing_index, require

METHODS = frame.ROUTES


def match_labels(facts):
    """Treat combined and standalone tags symmetrically and keep ambiguity."""
    group = {
        k: (r["start"], Decimal(r["value_usd_per_share"]))
        for k, r in facts.items()
        if k in ("joint", "diluted")
    }
    if not group:
        return {
            "status": "segmented_only" if facts["segmented_context_values"] else "no_entity_eps"
        }
    if len(set(group.values())) != 1:
        return {"status": "conflicting_tags"}
    start, value = next(iter(group.values()))
    kind = "both" if len(group) == 2 else next(iter(group))
    return {"status": "labelled", "source_tag": kind, "start": start, "value": str(value)}


def lookup(row, candidates, archive, key):
    if len(candidates) != 1:
        return {"status": "missing_10q" if not candidates else "multiple_10q"}
    acc, day = candidates[0]
    cik = row["cik"]
    index = archive.locate(key + "_10q", filing_index(cik, acc), 2 * MB)
    base = {"accession": acc, "filed": day.isoformat()}
    if not index:
        return base | {"status": "index_unavailable"}
    require(filings.index_date(index, acc, "Filing Date") == day, "10-Q SEC dates disagree")
    end = filings.index_date(index, acc, "Period of Report")
    base.update(accepted_et=filings.accepted(index, acc).isoformat(), end=end.isoformat())
    if abs((end - date(int(row["filed"][:4]), 6, 30)).days) > 7:
        return base | {"status": "outside_period"}
    try:
        url = xml.instance_url(index, cik, acc)
    except ValueError as exc:
        return base | {"status": "unsupported_index", "reason": str(exc)}
    instance = archive.locate(key + "_instance", url, 24 * MB)
    if not instance:
        return base | {"status": "instance_unavailable"}
    try:
        ref = xml.facts(instance, cik, end)
    except ValueError as exc:
        return base | {"status": "unsupported_facts", "reason": str(exc)}
    return (
        base
        | {
            "fiscal_quarter": ref["fiscal_quarter"],
            "segmented_values": ref["segmented_context_values"],
        }
        | match_labels(ref)
    )


def compare(value, truth):
    if value is None:
        return "abstain"
    if value == truth:
        return "correct"
    return "wrong_sign" if value * truth < 0 else "wrong_other"


def score(packet, choice, reference):
    truth = Decimal(reference["value"])
    values = {m: quantify(packet, choice[m]) for m in METHODS}
    return {
        "matches_in_text": sum(x == abs(truth) for x in packet.amounts.values()),
        "answers": {m: compare(v, truth) for m, v in values.items()},
    }


def order(exhibit, quarterly, series):
    """Floor receipts at the filing day before the 8-K-only delay."""
    out = {}
    for lag in (0, 60):
        timing, days = reading_clock.compare_pair(
            exhibit + timedelta(minutes=lag), quarterly, {"cut": series}
        )
        out[str(lag)] = {
            mode: {"order": timing["cut_" + mode], "first_dates": days["cut"][mode]}
            for mode in cadence.MODES
        }
    return out


def evaluate(sample, packets, choices, archive, fetch=False):
    candidates = defaultdict(list)
    for year, url in frame.MASTERS.items():
        path = sample["sources"][str(year)]
        require(path["url"] == url, "quarter directory changed")
        master, _ = filings.parse_master(
            filings.read_member(checked(path, 20 * MB), "master.idx", 64 * MB), ["10-Q"]
        )
        for acc, ids in master["10-Q"].items():
            for cik, d in ids:
                require(d.year == year and 7 <= d.month <= 9, "10-Q date outside master quarter")
                candidates[year, cik].append((acc, d))
    meta = json.loads(REFERENCE.read_bytes())["sources"]["cal_XNYS"]
    require(meta["url"] == URLS["cal_XNYS"], "expected XNYS")
    stock, _ = cadence.read_calendar(checked(meta, 12 * MB, fetch))
    series = reading_clock.timeline(stock, time(23, 30))
    results = {}
    for key, ev in sorted(packets.items()):
        row = sample["cases"][key]
        filing = date.fromisoformat(row["filed"])
        ref = lookup(row, candidates[filing.year, row["cik"]], archive, key)
        source = checked(sample["sources"][key + "_index"], 2 * MB)
        acc = row["accession"]
        require(filings.index_date(source, acc, "Filing Date") == filing, "8-K SEC dates disagree")
        received = filings.accepted(source, acc)
        case = {
            "season": filing.year,
            "accepted_et": received.isoformat(),
            "call": choices[key]["conditional_call"],
            "reference": ref,
        }
        if ref["status"] == "labelled":
            case.update(score(ev, choices[key], ref))
            q10 = checked(archive.rows[key + "_10q"], 2 * MB)
            qtime = filings.accepted(q10, ref["accession"])
            case["clock"] = order(
                xml.with_floor(received, filing),
                xml.with_floor(qtime, date.fromisoformat(ref["filed"])),
                series,
            )
        results[key] = case
    return results, meta["sha256"]


def tally(cases):
    out = {}
    for method in METHODS:

        def correct(case, m):
            return case["answers"][m] == "correct"

        counts = Counter(c["answers"][method] for c in cases)
        wins = sum(correct(x, method) and not correct(x, "proximity") for x in cases)
        lost = sum(not correct(x, method) and correct(x, "proximity") for x in cases)
        wrong = counts["wrong_sign"] + counts["wrong_other"]
        require(len(cases) == counts["correct"] + wrong + counts["abstain"], "unexpected answer")
        out[method] = {
            "correct": counts["correct"],
            "wrong": wrong,
            "wrong_sign": counts["wrong_sign"],
            "abstain": counts["abstain"],
            "gain_vs_proximity": wins,
            "lost_vs_proximity": lost,
        }
    return {"n": len(cases), "routes": out}


def clocks(cases):
    out = {}
    for lag in ("0", "60"):
        out[lag] = {}
        for mode in cadence.MODES:
            rows = [c for c in cases if c["clock"][lag][mode]["order"] == "8k_first"]
            d = Counter(c["clock"][lag][mode]["order"] for c in cases)
            out[lag][mode] = {
                "order": {k: d[k] for k in ("8k_first", "tie", "10q_first", "unknown")},
                "earlier": tally(rows),
            }
    return out


def summary(results):
    available = list(results.values())
    labelled = [c for c in available if c["reference"]["status"] == "labelled"]
    routed = [c for c in labelled if c["call"]]
    kept = [c for c in labelled if not c["call"]]
    return {
        "eligible": len(available),
        "dispositions": dict(Counter(c["reference"]["status"] for c in available)),
        "logical_calls_all": sum(c["call"] for c in available),
        "repeated_magnitudes": sum(c["matches_in_text"] > 1 for c in labelled),
        "no_matching_magnitude": sum(c["matches_in_text"] == 0 for c in labelled),
        "all_labelled": tally(labelled),
        "conditional_calls_labelled": tally(routed),
        "agreed_no_call_labelled": tally(kept),
        "loss": tally([c for c in labelled if Decimal(c["reference"]["value"]) < 0]),
        "nonloss": tally([c for c in labelled if Decimal(c["reference"]["value"]) >= 0]),
        "joint_only": tally([c for c in labelled if c["reference"]["source_tag"] == "joint"]),
        "shifted_end": tally([c for c in labelled if not c["reference"]["end"].endswith("-06-30")]),
        "by_season": {
            str(year): tally([c for c in labelled if c["season"] == year]) for year in frame.MASTERS
        },
        "timing": clocks(labelled),
    }


def verify_choices(sample, packets):
    old = json.loads(frame.PICKS.read_bytes())
    answers = {k: (c["assistant"], c["category"]) for k, c in old["selections"].items()}
    require(old == frame.seal(packets, answers, sample), "drift from frozen choices")
    return old["selections"]


def report(sample, packets, archive, fetch=False):
    choices = verify_choices(sample, packets)
    observations, calendar = evaluate(sample, packets, choices, archive, fetch)
    require(set(archive.rows) == archive.used, "extra or missing indices or labels")
    return {
        "picks_sha256": digest(frame.PICKS),
        "calendar_sha256": calendar,
        "scope": "Two reporting seasons. Original USD GAAP quarterly citations and potential date lead. AI decisions replayed from sealed pointers, not re-inferred. No prices, actual latency or trading outcomes.",
        "cases": observations,
        "summary": summary(observations),
        "sources": archive.rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="retrieve missing fixed public filings"
    )
    parser.add_argument(
        "--packet", action="store_true", help="print only the masked, untrusted evidence windows"
    )
    args = parser.parse_args()
    sample, packets = frame.replay(args.fetch)
    if args.packet:
        for k, r in sorted(packets.items()):
            print(k, sample["cases"][k]["filed"][:4], r.masked)
        return
    saved = json.loads(frame.REPORT.read_bytes())
    result = report(sample, packets, frame.Archive(saved["sources"], args.fetch), args.fetch)
    require(result == saved, "different replication results")
    print("Verified the separately frozen other-season citations and timing counts.")


if __name__ == "__main__":
    main()
