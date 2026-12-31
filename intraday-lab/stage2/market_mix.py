"""Audit previously published concentrations and changes in daily returns.

    python3 -I -S market_mix.py
    python3 -I -S market_mix.py --spy ../.cache/raw/SPY_1d.json

No imports from the models or external libraries. The optional pinned
SPY observations let the checker assign specific dates to the published
market states. No exposure or strategy is changed by this attribution.
"""
import argparse
from collections import defaultdict
import csv
from datetime import datetime
import gzip
import hashlib
import json
from math import expm1, fsum, isclose, log1p, sqrt
from pathlib import Path
from statistics import stdev
import sys
from zoneinfo import ZoneInfo

HOME = Path(__file__).resolve().parent
STAGES = ("develop", "validate", "test")
STATES = {"vol": ("low", "medium", "high"), "trend": ("down", "up")}


def load(path):
    reader = gzip.open if path.suffix == ".gz" else open
    with reader(path, "rt", encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def near(actual, expected, tolerance=2e-6):
    if not isclose(actual, float(expected), abs_tol=tolerance, rel_tol=2e-9):
        raise ValueError(f"{actual} vs {expected}")


def market(path):
    """Normalize the SPY date range at the eight decimals used by the manifest."""
    pin, = [r for r in load(HOME/"etf_inputs.csv") if r["symbol"] == "SPY"]
    rec, = json.loads(path.read_bytes())["chart"]["result"]
    fields, = rec["indicators"]["quote"]
    if rec["meta"]["symbol"] != "SPY" or rec["meta"]["dataGranularity"] != "1d":
        raise ValueError("Expected daily SPY")
    timezone = ZoneInfo("America/New_York")

    def day(t):
        return datetime.fromtimestamp(t, timezone).date().isoformat()

    div = defaultdict(float)
    for event in rec.get("events", {}).get("dividends", {}).values():
        div[day(event["date"])] += event["amount"]
    assert int(pin["splits"]) == 0
    assert all(not pin["start"] <= day(e["date"]) <= pin["end"]
               for e in rec.get("events", {}).get("splits", {}).values())
    names = ("open", "high", "low", "close", "volume")
    chunks = [","+",".join(names)+",dividend,split\n"]
    rows = {}
    for j, t in enumerate(rec["timestamp"]):
        k = day(t)
        if pin["start"] <= k <= pin["end"]:
            assert k not in rows
            values = [fields[n][j] for n in names]+[div[k], 1.]
            rounded = [round(x*1e8)/1e8 for x in values]
            rows[k] = (rounded[3], rounded[5])
            chunks.append(k+","+",".join(f"{x:.8f}" for x in rounded)+"\n")
    assert len(rows) == int(pin["days"]) and sorted(rows) == list(rows)
    if hashlib.sha256("".join(chunks).encode("ascii")).hexdigest() != pin["sha256"]:
        raise ValueError("SPY daily values do not match the pinned vintage")
    return rows


def labels(prices):
    result, daily = {}, []
    prior = None
    for d, (price, distribution) in prices.items():
        # Tag today before using its close or distribution.
        if len(daily) >= 20:
            past = daily[-20:]
            risk = stdev(past)*sqrt(252)
            result[d] = dict(vol="low" if risk < .15 else "medium" if risk < .25 else "high",
                             trend="down" if fsum(past) < 0 else "up")
        if prior is not None:
            daily.append((price+distribution)/prior-1)
        prior = price
    return result


def location(stage):
    return HOME/"results"/("test" if stage == "test" else "validate")/stage


def concentration(trades, shifts, returns, logs):
    selection = defaultdict(list)
    for row in trades:
        for kind in ("symbol", "group"):
            selection[row["rule"], kind, row[kind]].append(row)
    for s in shifts:
        key = s["rule"]
        part = selection.pop((key, s["dimension"], s["name"]))
        assert len(part) == int(s["trades"])
        impact = defaultdict(list)
        for t in part:
            impact[t["date"]].append(float(t["contribution"]))
        assert len(impact) == int(s["events"])
        near(fsum(float(r["pnl"]) for r in part), s["net_usd"], 2e-4)
        near(fsum(float(r["gross"]) for r in part), s["gross_usd"], 2e-4)
        near(100*sum(float(r["pnl"]) > 0 for r in part)/len(part), s["win_pct"])
        near(fsum(float(r["net_bp"]) for r in part)/len(part), s["net_bp"])
        near(1e4*fsum(fsum(v) for v in impact.values()), s["contribution_bp"], 2e-4)
        rr = returns[key]
        change = fsum(log1p(rr[d]-fsum(x))-log1p(rr[d]) for d, x in impact.items())
        near(100*expm1(logs[key]+change), s["ex_group_pct"])
    assert not selection


def verify_stage(stage, states=None):
    """Reconcile the partitions even in the absence of the daily input."""
    folder = location(stage)
    marks = load(folder/"regimes.csv.gz")
    holdings = load(folder/"concentration.csv.gz")
    trades = load(folder/"trades.csv.gz")
    dates = load(folder/"daily.csv.gz")
    days = [d["date"] for d in dates]
    assert days == sorted(set(days))
    buckets = defaultdict(list)
    for d in days:
        buckets["year", d[:4]].append(d)
        if states is not None:
            for a, b in states[d].items():
                buckets[a, b].append(d)
    if states is not None:
        assert days == [d for d in states if days[0] <= d <= days[-1]]
    tally = defaultdict(list)
    for t in trades:
        assert t["window"] == stage
        tally[t["rule"], t["date"]].append(t)
    keys = [k.split("/")[0] for k in dates[0] if k.endswith("/base")]
    assert len(keys) == 42 and all(r["window"] == stage for r in marks+holdings)
    returns = {k: {d["date"]: float(d[k+"/base"]) for d in dates} for k in keys}
    logs = {k: fsum(map(log1p, v.values())) for k, v in returns.items()}
    concentration(trades, holdings, returns, logs)
    index = {(r["rule"], r["dimension"], r["level"]): r for r in marks}
    axis = {**STATES, "year": sorted(set(d[:4] for d in days))}
    assert len(index) == len(marks) == len(keys)*sum(map(len, axis.values()))
    for name in keys:
        rr = returns[name]
        gross, filled, unresolved = {}, {}, {}
        capital = 30000.
        for day in days:
            complete = tally[name, day]
            gross[day] = fsum(float(u["gross"]) for u in complete)/capital
            filled[day] = len(complete)
            unresolved[day] = sum(int(u["outage"]) for u in complete)
            capital *= 1+rr[day]
        for kind, levels in axis.items():
            group = [index[name, kind, v] for v in levels]
            assert sum(int(x["sessions"]) for x in group) == len(days)
            assert sum(int(x["active"]) for x in group) == sum(v > 0 for v in filled.values())
            assert sum(int(x["trades"]) for x in group) == sum(filled.values())
            assert sum(int(x["unresolved"]) for x in group) == sum(unresolved.values())
            near(fsum(float(x["contribution_bp"]) for x in group), fsum(rr.values())*1e4, 2e-4)
            near(fsum(float(x["gross_bp"])*int(x["sessions"]) for x in group), fsum(gross.values())*1e4, 2e-4)
            near(fsum(log1p(float(x["total_pct"])/100) for x in group), logs[name])
            for v, r in zip(levels, group, strict=True):
                count = int(r["sessions"])
                near(float(r["contribution_bp"])/count, r["daily_bp"])
                if kind != "year" and states is None:
                    continue
                chosen = buckets[kind, v]
                assert len(chosen) == count
                assert sum(filled[d] > 0 for d in chosen) == int(r["active"])
                assert sum(filled[d] for d in chosen) == int(r["trades"])
                assert sum(unresolved[d] for d in chosen) == int(r["unresolved"])
                near(fsum(gross[d] for d in chosen)*1e4/count, r["gross_bp"])
                near(fsum(rr[d] for d in chosen)*1e4/count, r["daily_bp"])
                near(100*expm1(fsum(log1p(rr[d]) for d in chosen)), r["total_pct"])
    print(stage, len(days), "days,", len(marks), "regime and year rows,",
          len(holdings), "concentration rows reconciled", file=sys.stderr)
    return index


def decompose(before, after):
    """Symmetric difference of sums of weights times daily group means.

    >>> decompose([(1, 2.), (1, 4.)], [(2, 4.), (2, 6.)])
    (3.0, 5.0, 2.0, 0.0)
    >>> decompose([(3, 0.), (1, 4.)], [(1, 0.), (3, 4.)])
    (1.0, 3.0, 0.0, 2.0)
    """
    if not before or len(before) != len(after) or any(t[0] <= 0 for t in before+after):
        raise ValueError("Missing or unequal state sets")
    one = sum(n for n, u in before)
    two = sum(n for n, u in after)
    avg1 = fsum(n*u for n, u in before)/one
    avg2 = fsum(n*u for n, u in after)/two
    inside = mix = 0.
    for (n, u), (m, v) in zip(before, after, strict=True):
        inside += (n/one+m/two)*(v-u)/2
        mix += (v+u)*(m/two-n/one)/2
    near(inside+mix, avg2-avg1, 1e-10)
    return avg1, avg2, inside, mix


def report(first, second):
    result = []
    for key in sorted({k[0] for k in first}):
        for kind, levels in STATES.items():
            data = []
            for table in (first, second):
                rows = [table[key, kind, v] for v in levels]
                data.append([(int(r["sessions"]), float(r["daily_bp"])) for r in rows])
            x, y, a, b = decompose(*data)
            result.append(dict(rule=key, dimension=kind,
                               before_bp=round(x, 8), after_bp=round(y, 8), change_bp=round(y-x, 8),
                               within_bp=round(a, 8), mix_bp=round(b, 8)))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spy", type=Path, help="Optional original pinned SPY_1d.json")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Run without -O")
    states = labels(market(args.spy)) if args.spy else None
    if not states:
        print("No SPY input. Checking partitions, not individual market-state assignments.", file=sys.stderr)
    terms = [verify_stage(name, states) for name in STAGES]
    data = [dict(before=STAGES[j], after=STAGES[j+1], **r)
            for j in range(2) for r in report(terms[j], terms[j+1])]
    assert len(data) == 168
    writer = csv.DictWriter(sys.stdout, list(data[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(data)


if __name__ == "__main__":
    main()
