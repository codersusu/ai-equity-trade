"""Verify the start-month supplement with only the Python standard library.

    python3 -I -S start_dates.py > starts.csv
    python3 -I -S start_dates.py --rows > starts_by_date.csv

Uses published data to check all schedules, prior returns, order counts,
cash references and window identities, plus the first-month baseline ledgers.
New share quantities require the local observation panel. For actual orders,
use replay_starts.py or the independent validator start_orders.py.
No call to the trading models, no downloads.
"""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
import gzip
import hashlib
from math import expm1, fsum, isfinite, log1p
from pathlib import Path
from statistics import median
import sys

HOME = Path(__file__).resolve().parent
RESULTS = HOME/"results"
TABLE = HOME/"start_checks.csv.gz"


def records(path):
    reader = gzip.open if path.suffix == ".gz" else open
    with reader(path, "rt", encoding="ascii", newline="") as src:
        yield from csv.DictReader(src)


def close(x, y, tol=2e-8):
    if not abs(float(x)-float(y)) < tol:
        raise ValueError(f"{x} versus {y}")


def number(month):
    t = date.fromisoformat(month+"-01")
    return t.year*12+t.month-1


def windows(tags, width):
    """Group trading dates by calendar, without assuming 21-day months."""
    months = sorted(set(k[:7] for k in tags))
    if width < 1 or number(months[-1])-number(months[0])+1 != len(months):
        raise ValueError("Invalid start calendar")
    for j in range(len(months)+1-width):
        yield months[j:j+width]


def reference(rates, months, first, last):
    terms = []
    prior = first
    for m in months:
        r = rates[m]
        if m != months[0]:
            assert r["prior"] == prior
            terms.append(float(r["first_100"])-1)
        else:
            assert r["first"] == first
        terms.append(float(r["rest_100"])-1)
        prior = r["last"]
    assert last == prior and all(x >= 0 for x in terms)
    return 100*expm1(fsum(map(log1p, terms)))


def economics(r):
    n, fills, missed, unknown = (int(r[k]) for k in ("plans", "trades", "missed", "unresolved"))
    gross, cost, net = (float(r[k]) for k in ("gross_usd", "costs_usd", "net_usd"))
    assert n == fills+missed and missed >= 0 and 0 <= unknown <= fills
    assert (cost > 0) == bool(fills) and cost >= 0
    close(gross-cost, net)
    close(net/300, r["fresh_pct"])
    assert net > -30000 and isfinite(net)
    if not fills:
        assert net == 0


def check_stage(lookup, rates, stage):
    folder = RESULTS/("test" if stage == "test" else "validate")/stage
    days = list(records(folder/"daily.csv.gz"))
    calendar = [d["date"] for d in days]
    assert calendar == sorted(set(calendar))
    rules = sorted(k.split("/")[0] for k in days[0] if k.endswith("/base"))
    assert len(set(rules)) == len(rules) == 42
    dates = defaultdict(list)
    for d in calendar:
        dates[d[:7]].append(d)
    planned = Counter()
    done = defaultdict(list)
    for file in ("trades", "missed"):
        for t in records(folder/(file+".csv.gz")):
            key = t["rule"], t["date"][:7]
            assert t["window"] == stage and t["date"] in dates[key[1]] and key[0] in rules
            planned[key] += 1
            if file == "trades":
                done[key].append(t)
    for month, sessions in dates.items():
        ref = rates[month]
        assert ref["window"] == stage and int(ref["sessions"]) == len(sessions)
        assert sessions[0] == ref["first"] and sessions[-1] == ref["last"]
    for months in (12, 24):
        for chunk in windows(calendar, months):
            start, end = dates[chunk[0]][0], dates[chunk[-1]][-1]
            subset = [d for d in days if start <= d["date"] <= end]
            cash = reference(rates, chunk, start, end)
            for name in rules:
                plans = sum(planned[name, m] for m in chunk)
                for case in ("base", "stress_late"):
                    row = lookup.pop((stage, name, case, months, start))
                    assert row["end"] == end and int(row["sessions"]) == len(subset)
                    assert int(row["plans"]) == plans
                    economics(row)
                    close(row["cash_pct"], cash)
                    carried = 100*expm1(fsum(log1p(float(d[name+"/"+case])) for d in subset))
                    close(row["carried_pct"], carried)
                    if start != calendar[0]:
                        continue
                    close(row["fresh_pct"], carried)
                    if case == "base":
                        fills = [f for m in chunk for f in done[name, m]]
                        assert len(fills) == int(row["trades"])
                        assert sum(int(f["outage"]) for f in fills) == int(row["unresolved"])
                        close(fsum(float(f["gross"]) for f in fills), row["gross_usd"], 1e-4)
                        close(fsum(float(f["pnl"]) for f in fills), row["net_usd"], 1e-4)


def verified(path=TABLE):
    if not __debug__:
        raise RuntimeError("Run without -O")
    wanted = {name: h for h, name in (line.split("  ", 1) for line in
              (HOME/"evidence.sha256").read_text(encoding="ascii").splitlines())}
    if hashlib.sha256(path.read_bytes()).hexdigest() != wanted[TABLE.name]:
        raise ValueError("Unregistered start checks")
    rates = {r["month"]: r for r in records(RESULTS/"test/cash_months.csv")}
    data = list(records(path))
    lookup = {(r["window"], r["rule"], r["scenario"], int(r["months"]), r["start"]): r for r in data}
    assert len(rates) == 135 and len(lookup) == len(data) == 14112
    for stage in ("develop", "validate", "test"):
        check_stage(lookup, rates, stage)
    assert not lookup
    return data


def aggregate(rows):
    groups = defaultdict(list)
    for r in rows:
        key = r["window"], r["rule"], r["scenario"], r["months"]
        groups[key].append(r)
    for (stage, rule, case, months), part in groups.items():
        results = [float(r["fresh_pct"]) for r in part]
        old = [float(r["carried_pct"]) for r in part]
        levels = [float(r["cash_pct"]) for r in part]
        beats = [x > y for x, y in zip(results, levels, strict=True)]
        prior = [x > y for x, y in zip(old, levels, strict=True)]
        changed = sum(a != b for a, b in zip(beats, prior, strict=True))
        worst = min(part, key=lambda x: (float(x["fresh_pct"]), x["start"]))
        yield dict(window=stage, rule=rule, scenario=case, months=months, starts=len(part),
                   positive=sum(x > 0 for x in results), beat_cash=sum(beats),
                   median_pct=round(median(results), 8), worst_pct=round(min(results), 8),
                   worst_start=worst["start"], best_pct=round(max(results), 8),
                   uncertain=sum(int(r["unresolved"]) > 0 for r in part),
                   carried_beat_cash=sum(prior), changed_comparison=changed,
                   max_abs_change_pp=round(max(abs(x-y) for x, y in zip(old, results, strict=True)), 8))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", action="store_true", help="Print all starts instead of aggregates")
    opt = parser.parse_args()
    data = verified()
    summary = list(aggregate(data))
    assert len(summary) == 504
    rows = data if opt.rows else summary
    writer = csv.DictWriter(sys.stdout, list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    print("14,112 starts and 504 group summaries checked.", file=sys.stderr)


if __name__ == "__main__":
    main()
