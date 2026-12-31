"""Verify the frozen removal filing, prior-issuer, event and daily activity study.

This is a quarterly data audit. It does not establish a last tradable day.
"""

import argparse
import json
from collections import Counter
from datetime import date, datetime

from . import removal_clock as rc
from . import removal_events as revents
from . import removal_inputs as tr
from . import removal_reports as rr
from .sources import digest, require


def event_comparison(report, counts):
    """Do not promote a request for suspension to evidence of a suspension."""
    out = dict(report)
    status = report["status"] or ""
    if not status.startswith("reported_"):
        return out
    day = date.fromisoformat(report["trading_boundary"])
    before_open = status == "reported_before_open"
    require(before_open or status == "reported_after_close", "unexpected trading boundary")
    positive = {d for d, v in counts.items() if any(v)}
    if positive:
        out["positive_rows_during_or_after_reported_stop"] = sum(
            d > day or (d == day and before_open) for d in positive
        )
    return out


def describe(links, events, frame, clock, series, panel):
    rows = {}
    for key, link in links.items():
        n = frame[link["notice"]]
        sym = link["symbol"]
        counts = panel[sym] if sym else {}
        row = {
            "notice": n.acc,
            "symbol": sym,
            "activity": rc.summarize(counts) if sym else {"status": "no_link"},
            "notice_clock": rc.comparison(
                datetime.fromisoformat(link["accepted"]), n.filed, clock, counts, series
            ),
        }
        if "event" in link:
            rec = link["event"]
            row["event"] = rec["acc"]
            row["reading"] = event_comparison(events[key], counts)
            row["event_clock"] = rc.comparison(
                datetime.fromisoformat(rec["accepted"]),
                date.fromisoformat(rec["filed"]),
                clock,
                counts,
                series,
            )
        rows[key] = row
    return rows


def summary(rows):
    reports = [r["reading"] for r in rows.values() if "reading" in r]
    observed = [r for r in rows.values() if r["activity"]["status"] == "observed"]
    completed = {
        k: v for k, v in rows.items() if v.get("reading", {}).get("subject") == "completed"
    }
    return {
        "activity": dict(Counter(r["activity"]["status"] for r in rows.values())),
        "observed_code_days": sum(r["activity"]["code_rows"] for r in observed),
        "observed_positive_days": sum(r["activity"]["positive_rows"] for r in observed),
        "observed_notice_lags": dict(
            Counter(str(r["notice_clock"]["filed_date_minus_last_positive_days"]) for r in observed)
        ),
        "observed_count_with_trailing_zeros": sum(
            r["activity"]["trailing_zero_rows"] > 0 for r in observed
        ),
        "observed_count_of_trailing_zeros": sum(
            r["activity"]["trailing_zero_rows"] for r in observed
        ),
        "nearest_subjects": dict(Counter(r["subject"] for r in reports)),
        "trading_language": dict(Counter(r["status"] for r in reports if r["status"])),
        "notice_clock": rc.opportunity_summary(rows, "notice_clock"),
        "all_nearby_clock": rc.opportunity_summary(rows, "event_clock"),
        "completed_clock": rc.opportunity_summary(completed, "event_clock"),
    }


def evaluate(fetch=False):
    inputs, frame, paths, links = rr.replay(fetch)
    events = revents.classify(links, paths)
    clock, series = rc.timeline(inputs["cal_XNYS"])
    panel = rc.activity(
        inputs["midas_2019q4"], clock, {r["symbol"] for r in links.values() if r["symbol"]}
    )
    rows = describe(links, events, frame, clock, series, panel)
    return {
        "mapping_sha256": digest(rr.MAP),
        "scope": "2019Q4 SEC MIDAS positive counts for the prior cover code. Not auction data, liquidity, an exit price, or evidence of first public notice.",
        "cases": rows,
        "summary": summary(rows),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Retrieve missing frozen SEC notices and reports after the three main inputs are available",
    )
    result = evaluate(parser.parse_args().fetch)
    require(result == json.loads(tr.RESULTS.read_bytes()), "removal evidence changed")
    print("Verified 24 prior-issuer lookups, 17 nearby 8-Ks, and three bounded review schedules.")


if __name__ == "__main__":
    main()
