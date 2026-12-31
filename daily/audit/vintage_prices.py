"""Diagnose dated LEAN samples. Never choose prices, create a spliced history or infer fills."""

import csv
import json
from collections import Counter
from datetime import date
from decimal import Decimal as D
from itertools import pairwise

from . import archive_sources, history, markets
from .sources import ROOT, digest, require

PLAN = archive_sources.PLAN
FOLLOWUP = ROOT / "spec" / "vintage_checks.json"
GAP = (date(2004, 12, 1), date(2011, 3, 22))
EXAMPLES = ("7eb452672", "499248fe1")
SYMBOLS = ("spy", "qqq", "aapl")
CENT = D("0.01")


def sessions(symbol, days):
    first = history.QQQ_START if symbol == "qqq" else history.START
    return [d for d in days if first <= d <= history.END]


def at_least_5bp(old, current):
    return abs(old - current) * 10000 >= current * 5


def fields(previous, current):
    """Report differences, not errors. Price units must already agree."""
    common = sorted(previous.keys() & current.keys())
    if not common:
        return {"overlap": 0}
    out = {
        "overlap": len(common),
        "different": {
            name: sum(previous[d][i] != current[d][i] for d in common)
            for i, name in enumerate(("open", "high", "low", "close", "volume"))
        },
    }
    for name, i in (("open", 0), ("close", 3)):
        pairs = [(previous[d][i], current[d][i]) for d in common]
        # All files in the comparison are raw USD. Catch obviously incompatible scales.
        require(all(2 * v <= 3 * w and 2 * w <= 3 * v for v, w in pairs), "check units or outlier")
        worst = max(common, key=lambda d: abs(previous[d][i] / current[d][i] - 1))
        out[name] = {
            "gt_1c": sum(abs(v - w) > CENT for v, w in pairs),
            "ge_5bp": sum(at_least_5bp(v, w) for v, w in pairs),
            "largest_abs_bp": round(
                float(abs(previous[worst][i] / current[worst][i] - 1) * 10000), 4
            ),
            "first_max_date": str(worst) if previous[worst][i] != current[worst][i] else None,
        }
    return out


def schedule_counts(days, previous, current):
    """A date pair is incomplete if either side lacks an observation in either source."""
    buckets = {k: Counter() for k in ("day", "week", "month")}
    end = min(max(previous), max(current))
    for before, after in pairwise(days):
        if before.year < 2000 or after > end:
            continue
        tags = ["day"]
        if before.isocalendar()[:2] != after.isocalendar()[:2]:
            tags.append("week")
        if (before.year, before.month) != (after.year, after.month):
            tags.append("month")
        missing_previous = before not in previous or after not in previous
        missing_current = before not in current or after not in current
        for tag in tags:
            row = buckets[tag]
            row["pairs"] += 1
            if missing_previous or missing_current:
                row["incomplete"] += 1
                row["both_incomplete"] += int(missing_previous and missing_current)
                continue
            c = at_least_5bp(previous[before][3], current[before][3])
            o = at_least_5bp(previous[after][0], current[after][0])
            row["close_ge_5bp"] += int(c)
            row["open_ge_5bp"] += int(o)
            row["either_ge_5bp"] += int(o or c)
    names = (
        "pairs",
        "incomplete",
        "both_incomplete",
        "close_ge_5bp",
        "open_ge_5bp",
        "either_ge_5bp",
    )
    return {period: {n: r[n] for n in names} for period, r in buckets.items()}


def selected_examples(days, older, current, examples):
    output = {}
    for stamp in examples:
        d = date.fromisoformat(stamp)
        if d not in older or d not in current:
            output[stamp] = {"prior_available": d in older, "pinned_available": d in current}
            continue
        i = days.index(d)
        output[stamp] = {
            "older_minus_pin_bp": [
                round(float((D(a) / D(b) - 1) * 10000), 4)
                for a, b in zip(older[d], current[d], strict=True)
            ],
            "adjacent_pin_equal_ohlc": [
                str(other)
                for other in (days[i - 1], days[i + 1])
                if other in current and current[other][:4] == older[d][:4]
            ],
        }
    return output


def read_factors(path):
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.reader(file))
    dates = [date.fromisoformat(r[0]) for r in rows]
    require(dates == sorted(set(dates)) and len({len(r) for r in rows}) == 1, "bad factor list")
    require(len(rows[0]) in (3, 4), "factor shape")
    references = {}
    for i, (r, nxt) in enumerate(pairwise(rows)):
        d = dates[i]
        if GAP[0] <= d <= GAP[1] and [D(v) for v in r[1:3]] != [D(v) for v in nxt[1:3]]:
            price = D(r[3]) if len(r) == 4 else None
            require(price is None or price > 0, "missing event reference")
            references[d] = price
    return references


def identity_and_factors(paths):
    maps = {}
    for name, path in paths.items():
        if not name.startswith("sample_map_"):
            continue
        with path.open(encoding="utf-8-sig", newline="") as file:
            table = list(csv.reader(file))
        rows = [(d, sym) for d, sym, *rest in table]
        require(
            rows
            == [
                ("19990310", "qqq"),
                ("20041130", "qqq"),
                ("20110322", "qqqq"),
                ("20501231", "qqq"),
            ],
            "check ticker window",
        )
        maps[name] = {"same_through_dates": True, "venue_column": all(len(r) == 3 for r in table)}
    pin = read_factors(paths["factor_qqq"])
    results = {}
    for name, path in paths.items():
        if not name.startswith("sample_factor_"):
            continue
        refs = read_factors(path)
        same = refs.keys() & pin.keys()
        results[name] = {
            "gap_transitions": len(refs),
            "same_dates": len(same),
            "with_reference_price": sum(x is not None for x in refs.values()),
            "equal_to_pinned_price": sum(refs[d] is not None and refs[d] == pin[d] for d in same),
        }
    return maps, results, pin


def read_samples(paths, days, targets, spec):
    archive = {}
    output = {}
    for symbol in SYMBOLS:
        calendar = sessions(symbol, days)
        expected = set(calendar)
        baseline = markets.daily_bars(paths["bars_" + symbol], calendar[0], calendar[-1])
        store = archive[symbol] = {"pinned": baseline}
        by_digest = {}
        versions = {}
        revisions = archive_sources.HISTORY[f"daily/{symbol}.zip"]["revisions_descending"]
        # Name identical files by the two follow-up revisions, not by their later reverts.
        for rev in sorted(revisions, key=lambda x: x[:9] not in EXAMPLES):
            tag = rev[:9]
            key = f"sample_{symbol}_{tag}"
            sha = digest(paths[key])
            if sha in by_digest:
                versions[tag] = {"same_zip_as": by_digest[sha]}
                continue
            by_digest[sha] = tag
            data = markets.daily_bars(paths[key], calendar[0], calendar[-1])
            store[tag] = data
            first, last = min(data), max(data)
            extras = sorted(set(data) - expected)
            missing = sorted(d for d in expected if first <= d <= last and d not in data)
            nongap = [str(d) for d in missing if symbol != "qqq" or not GAP[0] <= d <= GAP[1]]
            info = versions[tag] = {
                "first": str(first),
                "last": str(last),
                "valid_sessions": len(data) - len(extras),
                # markets.daily_bars stops on invalid or duplicate rows.
                "invalid_or_duplicate": 0,
                "extras": len(extras),
                "missing_inside": len(missing),
                "other_missing": len(nongap),
                "other_missing_first_five": nongap[:5],
                "gap_sessions": sum(GAP[0] <= d <= GAP[1] for d in data if d in expected),
                "vs_pin": fields(data, baseline),
            }
            if symbol == "qqq":
                info["gap_reference_dates_present"] = len(targets.keys() & data.keys())
            if tag in EXAMPLES:
                info["calendar_pairs"] = schedule_counts(calendar, data, baseline)
                info["examples"] = selected_examples(
                    calendar, data, baseline, spec["known_examples"]
                )
        require(all(tag in store for tag in EXAMPLES), "follow-up revisions missing")
        output[symbol] = {
            "revisions": len(versions),
            "distinct_zips": len(by_digest),
            "files": versions,
        }
    return archive, output


def audit(paths):
    from .archive_closes import compare_cns

    spec = json.loads(FOLLOWUP.read_bytes())
    days = history.session_dates(paths["cal_XNYS"])
    maps, factors, refs = identity_and_factors(paths)
    archive, files = read_samples(paths, days, refs, spec)
    return {
        "plan_sha256": digest(PLAN),
        "followup_sha256": digest(FOLLOWUP),
        "daily": files,
        "maps": maps,
        "factors": factors,
        "cns": compare_cns(paths, days, archive, refs, spec),
    }
