"""Clock arithmetic, never a settlement service or an order simulator.

The public observations are retrospective only. See DATA.md for attribution.
"""

import argparse
import json
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import date, timedelta
from itertools import pairwise

from . import cadence
from . import funding_inputs as src
from .sources import digest, require

T2 = date(2017, 9, 5)
CLOSURES = {
    date(2004, 6, 11),
    date(2007, 1, 2),
    date(2012, 10, 29),
    date(2012, 10, 30),
    date(2018, 12, 5),
}
PREOPEN = "by_open_on_date"
AFTER = "after_end_of_date"


def guess(stock):
    """Fixed diagnostic only. Special closures cannot be known ahead of time."""
    remove = set()
    for year in range(2004, 2022):
        october = date(year, 10, 8)
        remove.add(october + timedelta(days=-october.weekday() % 7))
        veteran = date(year, 11, 11)
        if veteran.weekday() != 5:
            remove.add(veteran + timedelta(days=int(veteran.weekday() == 6)))
    return (set(stock) - remove) | CLOSURES


def difference(left, right):
    return {
        "common": len(left & right),
        "only_first": [d.isoformat() for d in sorted(left - right)],
        "only_second": [d.isoformat() for d in sorted(right - left)],
    }


def settlement_day(trade, days):
    """Use the lag in force on trade date, even if the date itself is not a label."""
    k = 3 if trade < T2 else 2
    slot = bisect_right(days, trade) + k - 1
    return days[slot] if slot < len(days) else None


def opening_index(maturity, stock, convention):
    require(convention in (PREOPEN, AFTER), "unknown cash convention")
    if maturity is None:
        return None
    locate = bisect_left if convention == PREOPEN else bisect_right
    pos = locate(stock, maturity)
    return pos if pos < len(stock) else None


def remaining(buy, next_review):
    """Potential attempts before the next anchor. A capped 3 means at least 3."""
    require(buy is not None and next_review is not None, "censored")
    return min(3, max(0, next_review - buy))


def maturity_pair(day, stock, labels, gaps):
    """A missing date ends the current run. Never count beyond it on either clock."""
    i = bisect_left(gaps, day)
    stop = gaps[i] if i < len(gaps) else date.max
    obs = settlement_day(day, labels)
    naive = settlement_day(day, stock)
    reason = None
    if day == stop:
        reason = "sale_in_gap"
    elif obs is None or naive is None:
        reason = "maturity_end"
    elif max(obs, naive) >= stop:
        reason = "maturity_gap"
    return obs, naive, stop, reason


def tabulate(anchors, stock, labels, era, gaps=()):
    """A date comparison and a stricter, paired comparison requiring both next buys."""
    require(
        sorted(set(anchors)) == anchors
        and sorted(set(stock)) == stock
        and sorted(set(labels)) == labels
        and tuple(sorted(set(gaps))) == tuple(gaps)
        and era in ("T2", "T3", "all")
        and all(0 <= idx < len(stock) for idx in anchors),
        "unordered calendar, anchor or era",
    )
    selected = Counter()
    for j, pos in enumerate(anchors):
        day = stock[pos]
        if era != "all" and era != ("T3" if day < T2 else "T2"):
            continue
        selected["all"] += 1
        obs, naive, stop, reason = maturity_pair(day, stock, labels, gaps)
        if reason:
            selected["date_censored"] += 1
            selected[reason] += 1
            continue
        selected["date_comparable"] += 1
        selected[
            "date_earlier" if obs < naive else "date_later" if obs > naive else "date_equal"
        ] += 1
        nxt = anchors[j + 1] if j + 1 < len(anchors) else None
        for rule in (AFTER, PREOPEN):
            a = opening_index(obs, stock, rule)
            b = opening_index(naive, stock, rule)
            if a is None or b is None:
                selected[rule, "no_buy_date"] += 1
                selected[rule, "buy_end"] += 1
                continue
            if stock[max(a, b)] >= stop:
                selected[rule, "no_buy_date"] += 1
                selected[rule, "buy_gap"] += 1
                continue
            require(a > pos and b > pos, "purchase before observed sale")
            selected[rule, "first_opportunities"] += 1
            selected[rule, "shift", a - b] += 1
            selected[rule, "delay", a - pos] += 1
            if nxt is None:
                selected[rule, "no_next_anchor"] += 1
                selected[rule, "anchor_end"] += 1
                continue
            if stock[nxt] >= stop:
                selected[rule, "no_next_anchor"] += 1
                selected[rule, "anchor_gap"] += 1
                continue
            x, y = remaining(a, nxt), remaining(b, nxt)
            selected[rule, "paired"] += 1
            selected[rule, "observed", x] += 1
            selected[rule, "naive", y] += 1
            selected[rule, "transitions", f"{y}_to_{x}"] += 1

    def stats(rule):
        totals = {
            k: selected[rule, k]
            for k in (
                "no_buy_date",
                "first_opportunities",
                "no_next_anchor",
                "paired",
                "buy_end",
                "buy_gap",
                "anchor_end",
                "anchor_gap",
            )
        }
        require(
            totals["first_opportunities"] + totals["no_buy_date"] == selected["date_comparable"]
            and totals["no_buy_date"] == totals["buy_end"] + totals["buy_gap"]
            and totals["no_next_anchor"] == totals["anchor_end"] + totals["anchor_gap"]
            and totals["paired"] + totals["no_next_anchor"] == totals["first_opportunities"],
            "inconsistent censoring",
        )
        for field in ("observed", "naive", "transitions", "shift", "delay"):
            series = {
                str(k[2]): v
                for k, v in selected.items()
                if isinstance(k, tuple) and len(k) == 3 and k[:2] == (rule, field)
            }
            require(
                sum(series.values())
                == totals["first_opportunities" if field in ("shift", "delay") else "paired"],
                "denominator mismatch",
            )
            totals[field] = series
        return totals

    dates = {
        k: selected[k]
        for k in (
            "all",
            "date_censored",
            "sale_in_gap",
            "maturity_gap",
            "maturity_end",
            "date_comparable",
            "date_earlier",
            "date_equal",
            "date_later",
        )
    }
    require(
        dates["date_censored"] + dates["date_comparable"] == dates["all"]
        and dates["sale_in_gap"] + dates["maturity_gap"] + dates["maturity_end"]
        == dates["date_censored"]
        and dates["date_earlier"] + dates["date_equal"] + dates["date_later"]
        == dates["date_comparable"],
        "date counts",
    )
    return {**dates, AFTER: stats(AFTER), PREOPEN: stats(PREOPEN)}


def collisions(stock, labels, gaps=()):
    groups = {"observed": {}, "naive": {}}
    for day in stock:
        obs, naive, _, reason = maturity_pair(day, stock, labels, gaps)
        if not reason:
            for name, value in (("observed", obs), ("naive", naive)):
                groups[name].setdefault(str(value), []).append(str(day))
    return {
        name: {k: v for k, v in values.items() if len(v) > 1} for name, values in groups.items()
    }


def verified_gaps(model, cns):
    dates = json.loads(src.GAPS.read_bytes())["unresolved"]
    gaps = tuple(map(date.fromisoformat, dates))
    require(
        gaps == tuple(sorted(model - cns)) and not cns - model,
        "unaccounted settlement difference",
    )
    long = [[str(a), str(b)] for a, b in pairwise(sorted(cns)) if (b - a).days > 4]
    require(all(any(a < d < b for d in dates) for a, b in long), "unexplained interruption")
    return gaps, long


def analyze(sessions, cns, bank):
    require(
        sessions == sorted(set(sessions)) and sessions[0] < src.FIRST and sessions[-1] == src.LAST,
        "stock dates",
    )
    stock = [s for s in sessions if src.EARLIEST <= s <= src.LAST]
    days = set(stock)
    labels = sorted(cns)
    require(
        min(cns) == src.EARLIEST and max(cns) == src.LAST and not CLOSURES & days,
        "CNS bounds or stock closures",
    )
    effr = {t for t in bank if src.EARLIEST <= t <= src.LAST}
    model = guess(days)
    gaps, long = verified_gaps(model, cns)
    anchor_ids = {mode: [] for mode in cadence.MODES}
    uncovered = Counter()
    where = {d: i for i, d in enumerate(stock)}
    for prior, day in pairwise(sessions):
        if not src.FIRST <= day <= src.LAST:
            continue
        for mode, yes in cadence.time_keys(prior, day).items():
            if yes:
                if day < src.EARLIEST:
                    uncovered[mode] += 1
                else:
                    anchor_ids[mode].append(where[day])
    return {
        "before_first_label": dict(uncovered),
        "labels": {"stock": len(stock), "cns": len(labels), "bank": len(effr)},
        "stock_vs_cns": difference(days, cns),
        "bank_vs_stock": difference(effr, days),
        "bank_vs_cns": difference(effr, cns),
        "stock_intersect_bank_vs_cns": difference(days & effr, cns),
        "diagnostic_vs_cns": difference(model, cns),
        "long_gaps_over_four_calendar_days": long,
        "excluded_dates": [str(d) for d in gaps],
        "collisions": collisions(stock, labels, gaps),
        "sale_funding": {
            mode: {era: tabulate(anchors, stock, labels, era, gaps) for era in ("T3", "T2", "all")}
            for mode, anchors in anchor_ids.items()
        },
    }


def audit(extra, fetch=False):
    plan = json.loads(src.PLAN.read_bytes())
    require(
        [plan[k] for k in ("first", "last", "T2_start_trade")]
        == [str(src.FIRST), str(src.LAST), str(T2)],
        "changed calendar scope",
    )
    hashes, paths, sessions, effr = src.inputs(extra, fetch)
    totals, labels = src.combine(paths)
    return {
        "attribution": src.NOTICE,
        "scope": "Distinct retrospective CNS date labels, exchange sessions and EFFR effective dates. Never proof of settlement, funds release, prices, an order, tradeability or performance.",
        "plan_sha256": digest(src.PLAN),
        "coverage_sha256": digest(src.COVERAGE),
        "gaps_sha256": digest(src.GAPS),
        "primary_sha256": hashes,
        "sources": extra,
        "archives": totals,
        "checks": analyze(sessions, labels, effr),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fetch", action="store_true", help="retrieve missing fixed public archives only"
    )
    ref = json.loads(src.REPORT.read_bytes())
    require(
        ref["plan_sha256"] == digest(src.PLAN)
        and ref["coverage_sha256"] == digest(src.COVERAGE)
        and ref["gaps_sha256"] == digest(src.GAPS),
        "different funding plan",
    )
    require(ref == audit(ref["sources"], parser.parse_args().fetch), "funding checks changed")
    print("Verified archived funding dates and all three review schedules.")
    print(src.NOTICE)


if __name__ == "__main__":
    main()
