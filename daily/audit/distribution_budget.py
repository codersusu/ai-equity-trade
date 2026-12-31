"""Independent entitlement snapshots. There are no orders, fills or cumulative account."""

import argparse
import json
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import date
from decimal import Decimal as D
from itertools import pairwise, product
from statistics import median

from . import affordability as cash
from . import cadence, history, limit_clock, markets, sources
from .reading_inputs import checked
from .sources import CACHE, MB, REFERENCE, ROOT, digest, require

PLAN = ROOT / "spec/distribution_budget.json"
REPORT = ROOT / "evidence/distribution_budget.json"
SPECIAL = date(2004, 11, 15)
CAPITALS = (1000, 10000, 100000)
RATES = {"gross": D(1), "retained70": D(".7")}
FREE = ("none", "residual")
TIMINGS = ("scheduled", "later")


def events(path):
    included = {}
    seen, excluded = set(), []
    with markets.sheet(path) as tab:
        for r in tab.iter_rows(min_row=2, values_only=True):
            if r[1] != "SPY":
                continue
            ex, record, pay = [markets.parse_date(r[i], "%m/%d/%Y") for i in (3, 4, 5)]
            if not 2002 <= ex.year <= 2010:
                continue
            amount = sum(D(str(x or 0).strip()) for x in r[6:9])
            require(ex not in seen and amount > 0, "duplicate event or invalid distribution")
            seen.add(ex)
            if flag := history.payment_check(ex, record, pay):
                excluded.append(flag)
            else:
                included[ex] = (pay, amount)
    require(SPECIAL in included, "expected the off-cycle distribution")
    return dict(sorted(included.items())), excluded


def calendar(dates):
    require(dates == sorted(set(dates)), "invalid calendar")
    return {
        m: [d for d, nxt in pairwise(dates) if cadence.time_keys(d, nxt)[m]] for m in cadence.MODES
    }


def review(pay, dates, cuts):
    """A later credit need not move a weekly or monthly review."""
    j = bisect_right(dates, pay)
    require(0 < j < len(dates), "uncovered payment")
    now, later = bisect_left(cuts, pay), bisect_left(cuts, dates[j])
    require(later < len(cuts), "missing review")
    return {"scheduled": cuts[now], "later": cuts[later]}


def budget(capital, initial, amount):
    shares = cash.quantity_at_cap(initial, D(capital))
    residual = D(capital) - cash.cash_needed(shares, initial)
    require(amount > 0 and residual >= 0, "invalid hypothetical entitlement")
    credits = {k: cash.floor_cent(amount * shares * r) for k, r in RATES.items()}
    return {"none": D(0), "residual": residual}, credits


def incremental(cap, available, credit):
    require(credit >= 0, "negative distribution")
    return cash.quantity_at_cap(cap, available + credit) - cash.quantity_at_cap(cap, available)


def changes(x, y):
    require(len(x) == len(y) > 0, "incomplete comparison")
    return sum(a != b for a, b in zip(x, y, strict=True))


def summarize(calendar_rows, balances, index):
    output = {}
    for capital in CAPITALS:
        results = {}
        for rate, free, mode, when in product(RATES, FREE, cadence.MODES, TIMINGS):
            results[rate, free, mode, when] = [
                incremental(row[mode][when], bal[0][free], bal[1][rate])
                for row, bal in zip(calendar_rows, balances[capital], strict=True)
            ]
        rows = []
        for (rate, free, mode, when), sizes in results.items():
            rows.append(
                {
                    "cash": free,
                    "retained": rate,
                    "mode": mode,
                    "credit": when,
                    "hist": {str(k): v for k, v in sorted(Counter(sizes).items())},
                    "positive": sum(s > 0 for s in sizes),
                    "special": sizes[index],
                    "different_from_scheduled": changes(
                        sizes, results[rate, free, mode, "scheduled"]
                    ),
                    "different_from_gross": changes(sizes, results["gross", free, mode, when]),
                    "different_from_daily": changes(sizes, results[rate, free, "daily", when]),
                }
            )
        output[str(capital)] = rows
    return output


def study(dates, prices, included):
    cuts = calendar(dates)
    delays = {mode: {k: [] for k in TIMINGS} for mode in cuts}
    balances = {c: [] for c in CAPITALS}
    calendar_rows = []
    for ex, (pay, amount) in included.items():
        i = bisect_left(dates, ex)
        require(0 < i < len(dates) and dates[i] == ex, "check ex date")
        before = dates[i - 1]
        require(before in prices, "missing pre-event close")
        initial = cash.limit(prices[before][3])
        for capital, entry in balances.items():
            entry.append(budget(capital, initial, amount))
        row = {}
        for mode, ticks in cuts.items():
            row[mode] = {}
            for k, d in review(pay, dates, ticks).items():
                require(d.year <= 2011 and d in prices, "missing or late review close")
                row[mode][k] = cash.limit(prices[d][3])
                delays[mode][k].append((d - pay).days)
        calendar_rows.append(row)
    summary = {}
    for mode, data in delays.items():
        summary[mode] = {
            k: {"min": min(v), "median": median(v), "max": max(v)} for k, v in data.items()
        }
        summary[mode]["moved"] = changes(data["scheduled"], data["later"])
    return {
        "included": len(included),
        "review_delay_calendar_days": summary,
        "incremental_whole_shares": summarize(
            calendar_rows, balances, list(included).index(SPECIAL)
        ),
    }


def audit(fetch=False):
    primary = json.loads(REFERENCE.read_bytes())["sources"]
    hashes, paths = {}, {}
    for k in json.loads(PLAN.read_bytes())["inputs"]:
        meta = primary[k]
        require(sources.URLS[k] == meta["url"], "changed fixed source")
        sha = hashes[k] = meta["sha256"]
        if fetch and not (CACHE / "objects" / sha).exists():
            require(sources.fetch(k, CACHE)["sha256"] == sha, "changed version")
        paths[k] = checked(meta, 2 * MB)
    dates, _ = cadence.read_calendar(paths["cal_XNYS"])
    daily = limit_clock.schedule(dates)["daily"]
    limit_clock.check_splits(daily, markets.factor_rows(paths["factor_spy"]))
    prices = markets.daily_bars(paths["bars_spy"], daily[0][0], daily[-1][1])
    included, excluded = events(paths["spy_distributions"])
    return {
        "spec_sha256": digest(PLAN),
        "primary_sha256": hashes,
        "excluded": excluded,
        **study(dates, prices, included),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--fetch", action="store_true", help="retrieve missing fixed inputs")
    args = cli.parse_args()
    require(audit(args.fetch) == json.loads(REPORT.read_bytes()), "changed cash or clock results")
    print("Verified SPY distributions, cash sensitivities and whole-share thresholds. No trades.")


if __name__ == "__main__":
    main()
