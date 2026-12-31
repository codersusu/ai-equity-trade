"""Reprice fixed outlays from monthly factors using only the Python standard library.

An optional --source PATH redoes every overnight from the exact published
H.15 vintage. Neither mode downloads files or imports the trading models.
"""
import argparse
import csv
from datetime import date, timedelta
import gzip
import hashlib
from math import isclose, prod
from pathlib import Path

OUT = Path(__file__).resolve().parent/"results"


def read(path):
    with (gzip.open if path.suffix == ".gz" else open)(path, "rt", newline="") as file:
        return list(csv.DictReader(file))


def index(table, *keys):
    result = {tuple(row[k] for k in keys): row for row in table}
    assert len(result) == len(table)
    return result


def near(value, actual, tol=4e-7):
    if not isclose(float(value), float(actual), abs_tol=tol, rel_tol=2e-10):
        raise ValueError(f"{value} versus {actual}")


def source_rates(path):
    if not path:
        return None
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != "81581e5c908d683b74ebef2580fde833deaa55656d329bf05e468babf7abd746":
        raise ValueError("Wrong three-month yield observations")
    return {date.fromisoformat(r["observation_date"]): float(r["DGS3MO"])
            for r in read(path) if r["DGS3MO"]}


def raw_factor(data, start, stop, fraction):
    result = 1.
    while start < stop:
        look = start-timedelta(days=1)
        while look not in data:
            look -= timedelta(days=1)
        result *= 1 + data[look]*fraction/(100*365)
        start += timedelta(days=1)
    return result


def inspect_month(row, dates, prior, source):
    start, end = dates[0], dates[-1]
    assert int(row["sessions"]) == len(dates)
    assert (row["prior"], row["first"], row["last"]) == (prior, start, end)
    a, b, c = map(date.fromisoformat, (prior, start, end))
    assert int(row["nights"]) == (c-a).days
    result = {0: (1., 1.)}
    for share in (50, 100):
        x, y = (float(row[f"{kind}_{share}"]) for kind in ("first", "rest"))
        for left, right, value in [(a, b, x), (b, c, y)]:
            if source is not None:
                exact = raw_factor(source, left, right, share/100)
                assert abs(exact-value) < 1e-14
            assert 1. <= value <= (1.+.2/365)**((right-left).days)+1e-13
        result[share] = x, y
    for full, half in zip(result[100], result[50], strict=True):
        assert half-1e-14 <= full <= half**2+1e-13
    return result


def independent(factors, one, principal):
    # Carry each first-close bill forward at all subsequent returns.
    # In contrast to the calculation in cash_hurdle.py, no daily state
    # or daily fee coefficient is propagated.
    steps = []
    for (first, rest), returns in zip(factors, one, strict=True):
        steps.append((first*returns[0], rest*prod(returns[1:])))
    no_fee = principal*prod(a*b for a, b in steps)
    burden = 0.
    forward = 1.
    for a, b in reversed(steps):
        burden += b*forward
        forward *= a*b
    return no_fee, burden, steps


def check_bill(steps, principal, charge):
    capital = principal
    for a, b in steps:
        capital = (capital*a-charge)*b
        if capital <= 0.:
            return None
    return capital


def verify(root, source=None):
    if not __debug__:
        raise RuntimeError("Run without -O")
    raw = source_rates(source)
    master = root/"test"
    months = index(read(master/"cash_months.csv"), "window", "month")
    table = index(read(master/"cash_hurdles.csv"), "window", "rule", "scenario", "credit_pct")
    original = index(read(master/"retail.csv"), "rule")
    assert len(months) == 135 and len(table) == 1134 and len(original) == 42
    for stage in ("develop", "validate", "test"):
        folder = root/("test" if stage == "test" else "validate")
        days = read(folder/stage/"daily.csv.gz")
        groups = {}
        for day in days:
            groups.setdefault(day["date"][:7], []).append(day)
        checks = index(read(folder/"summary.csv"), "window", "rule", "scenario")
        i = days[0]["date"]
        factors = {0: [], 50: [], 100: []}
        for ym, part in groups.items():
            r = inspect_month(months.pop((stage, ym)), [d["date"] for d in part], i, raw)
            for share in factors:
                factors[share].append(r[share])
            i = part[-1]["date"]
        full = prod(x*y for x, y in factors[100])
        for (rule,), prior in original.items():
            for case, initial in [("10k", 10000), ("base", 30000), ("stress_late", 30000)]:
                series = [[1+float(d[rule+"/"+case]) for d in part] for part in groups.values()]
                target = full*initial
                for share, cash in factors.items():
                    r = table.pop((stage, rule, case, str(share)))
                    assert int(r["days"]) == len(days) and int(r["months"]) == len(groups)
                    assert int(r["principal"]) == initial
                    a, b, steps = independent(cash, series, initial)
                    near(r["cash_earnings"], target-initial)
                    near(r["net_zero"], a-initial)
                    near(r["vs_cash_zero"], a-target)
                    near(r["loss_per_dollar"], b)
                    near(r["fee_flat"], (a-initial)/b)
                    near(r["fee_vs_cash"], (a-target)/b)
                    for key, goal in [("fee_flat", initial), ("fee_vs_cash", target)]:
                        near(check_bill(steps, initial, float(r[key])), goal)
                    value = check_bill(steps, initial, 99.)
                    assert int(r["depleted_99"]) == int(value is None)
                    if value is not None:
                        near(r["net_99"], value-initial)
                        near(r["vs_cash_99"], value-target)
                    else:
                        assert r["net_99"] == r["vs_cash_99"] == ""
                    if not share:
                        near(checks[stage, rule, case]["net_usd"], a-initial, .0001)
                    if stage == "test" and case == "base":
                        which = {0: "0", 50: "half", 100: "full"}[share]
                        near(prior["minus_cash_"+which+"_usd"], a-target, .0001)
                        near(prior["hurdle_usd"], target-initial, .0001)
                        if share == 0:
                            near(prior["fee_99_ending_pnl_usd"], value-initial, .0001)
    assert not table and not months
    print("Verified 1,134 overhead comparisons and 135 monthly factors",
          "against the pinned yield file" if raw else "from the release")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    cli.add_argument("--source", type=Path)
    args = cli.parse_args()
    verify(args.out, args.source)
