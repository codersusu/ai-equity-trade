"""SPY raw-price and pre-order budget diagnostic, independent of any signal or holding."""

import argparse
import json
from collections import Counter
from decimal import Decimal as D
from itertools import pairwise

from . import affordability, auction_access, cadence, costs, markets, sources
from .reading_inputs import checked
from .sources import CACHE, MB, REFERENCE, ROOT, digest, require

PLAN = ROOT / "spec/limit_clock.json"
REPORT = ROOT / "evidence/limit_clock.json"
SIDE = ("below", "equal", "above")


def side(value, reference):
    require(value > 0 and reference > 0, "positive prices required")
    if value == reference:
        return "equal"
    return "above" if value > reference else "below"


def schedule(dates):
    """D1 determines inclusion, D0 determines the original cap, D2 can be absent."""
    require(dates == sorted(set(dates)), "invalid calendar")
    clock = {key: [] for key in cadence.MODES}
    for i, (d0, d1) in enumerate(pairwise(dates)):
        if not 2000 <= d1.year <= 2011:
            continue
        d2 = dates[i + 2] if i + 2 < len(dates) and dates[i + 2].year <= 2011 else None
        for key, active in cadence.time_keys(d0, d1).items():
            if active:
                clock[key].append((d0, d1, d2))
    return clock


def check_splits(times, factors):
    lo, hi = times[0][0], times[-1][1]
    require(
        not any(
            lo <= d < hi and before != after
            for (d, _, before, _), (_, _, after, _) in pairwise(factors)
        ),
        "resolve SPY split first",
    )


def label(rows, prices):
    return {
        d1: side(prices[d1][0], affordability.limit(prices[d0][3]))
        if d0 in prices and d1 in prices
        else "missing"
        for d0, d1, _ in rows
    }


def budget(candidates, capital):
    """Use only the two completed closing references. No D2 price as input."""
    changes = Counter()
    peak = D(0)
    day = None
    for d1, old, new in candidates:
        initial = affordability.quantity_at_cap(old, capital)
        updated = affordability.quantity_at_cap(new, capital)
        gap = affordability.cash_needed(initial, new) - capital
        require((gap > 0) == (updated < initial), "capacity discrepancy")
        changes["smaller" if updated < initial else "larger" if updated > initial else "same"] += 1
        if gap > peak:
            peak = gap
            day = str(d1)
    return {
        "smaller": changes["smaller"],
        "same": changes["same"],
        "larger": changes["larger"],
        "maximum_extra_reserve_usd": str(peak),
        "earliest_largest_gap_d1": day,
    }


def counts(states):
    values = Counter(states)
    return {k: values[k] for k in (*SIDE, "missing")}


def summarize(rows, prices):
    states = label(rows, prices)
    year = {y: [] for y in range(2000, 2012)}
    lows = Counter()
    risk = 0
    cross = Counter()
    candidates = []
    skipped = 0
    for d0, d1, d2 in rows:
        year[d1.year].append(states[d1])
        if states[d1] == "missing":
            continue
        risk += prices[d1][0] <= D("0.98") * prices[d0][3]
        if states[d1] != "above":
            continue
        old = affordability.limit(prices[d0][3])
        lows[side(prices[d1][2], old)] += 1
        if d2 is None or d2 not in prices:
            skipped += 1
            continue
        new = affordability.limit(prices[d1][3])
        candidates.append((d1, old, new))
        opening = prices[d2][0]
        cross[side(opening, old), side(opening, new)] += 1
    require(len(candidates) + skipped == sum(lows.values()), "missing cap comparison")
    return {
        "first": counts(states.values()),
        "first_at_or_below_98pct_of_d0_close": risk,
        "early": counts(s for d, s in states.items() if d <= auction_access.EARLY_END),
        "first_by_year": {str(k): counts(v) for k, v in year.items()},
        "above_then_low": {k: lows[k] for k in SIDE},
        "above_no_second": skipped,
        "second_old_by_new": {i: {j: cross[i, j] for j in SIDE} for i in SIDE},
        "above_then_second_below_new": sum(cross[i, "below"] for i in SIDE),
        "size_under_new_cap": {str(c): budget(candidates, D(c)) for c in costs.BALANCES},
    }


def compare(rows, primary, other):
    a = label(rows, primary)
    b = label(rows, other)
    common = sorted(d for d in a if "missing" not in (a[d], b[d]))
    return {
        "scheduled": len(a),
        "common": len(common),
        "only_primary_above": [str(d) for d in common if a[d] == "above" and b[d] != "above"],
        "only_other_above": [str(d) for d in common if a[d] != "above" and b[d] == "above"],
        "changed_equality": [str(d) for d in common if (a[d] == "equal") != (b[d] == "equal")],
    }


def audit(fetch=False):
    keys = json.loads(PLAN.read_bytes())["inputs"]
    primary = json.loads(REFERENCE.read_bytes())["sources"]
    hashes, paths, unique = {}, {}, {}
    for k in keys:
        meta = primary[k]
        require(sources.URLS[k] == meta["url"], "changed fixed source")
        sha = hashes[k] = meta["sha256"]
        if fetch and not (CACHE / "objects" / sha).exists():
            require(sources.fetch(k, CACHE)["sha256"] == sha, "changed version")
        paths[k] = checked(meta, 2 * MB)
        if k.startswith(("bars_spy", "sample_spy_")):
            unique.setdefault(sha, k)
    require("bars_spy" in unique.values() and len(unique) == 4, "different SPY file count")
    dates, _ = cadence.read_calendar(paths["cal_XNYS"])
    clock = schedule(dates)
    daily = clock["daily"]
    check_splits(daily, markets.factor_rows(paths["factor_spy"]))
    prices = {k: markets.daily_bars(paths[k], daily[0][0], daily[-1][1]) for k in unique.values()}
    return {
        "spec_sha256": digest(PLAN),
        "primary_sha256": hashes,
        "files": {
            k: {m: summarize(rows, p) for m, rows in clock.items()} for k, p in prices.items()
        },
        "against_project_file": {
            k: {m: compare(rows, prices["bars_spy"], p) for m, rows in clock.items()}
            for k, p in prices.items()
            if k != "bars_spy"
        },
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fetch", action="store_true", help="retrieve missing fixed inputs")
    args = cli.parse_args()
    require(
        audit(args.fetch) == json.loads(REPORT.read_bytes()), "opening limit comparison changed"
    )
    print("Verified raw opening fields and reserve comparisons for four SPY samples. No fills.")


if __name__ == "__main__":
    main()
