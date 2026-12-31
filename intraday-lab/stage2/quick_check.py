"""Read the published ledgers without packages or network access.

    python3 -I -S quick_check.py

Walk the 42 cash accounts forward from dollar fills, independently of
the strategy engine. This checks T+1 funding and the risk criteria. It
does not reconstruct signals or resample the released single-test p values.
"""
import csv
from collections import defaultdict
from datetime import date
import gzip
import hashlib
from math import ceil, expm1, fsum, isclose, log1p, prod, sqrt
from pathlib import Path
from statistics import mean, stdev

HOME = Path(__file__).resolve().parent
RESULTS = HOME/"results"
HALF = {"core": .5, "sector": 1., "style": 1., "industry": 1.5, "overseas": 1.5}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def near(actual, expected, tag, tol=1e-6):
    check(isclose(actual, float(expected), abs_tol=tol, rel_tol=1e-9), f"{tag}: {actual} vs {expected}")


def records(path):
    reader = gzip.open if path.suffix == ".gz" else open
    with reader(path, "rt", encoding="utf-8", newline="") as src:
        yield from csv.DictReader(src)


def fingerprint(base, file, *, inputs=False):
    registered = {}
    for line in file.read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        check(name not in registered, f"Repeated record in {file}")
        registered[name] = digest
    if inputs:
        # A reader may have their own files in this directory. Check only
        # the release inventory, including the two subsidiary manifests.
        required = {"mark_checks.csv.gz", "ticket_checks.csv", "start_checks.csv.gz",
                    "results.sha256", "local_run.sha256"}
        check(len(registered) == 81 and required <= registered.keys(), "Incomplete evidence inventory")
        for name in registered:
            check(Path(name).name == name and name.endswith((".csv", ".csv.gz", ".json", ".sha256")),
                  f"Invalid evidence path {name}")
        paths = {name: base/name for name in registered}
    else:
        paths = {p.relative_to(base).as_posix(): p for p in base.rglob("*") if p.is_file()}
        check(paths.keys() == registered.keys() and paths, f"Result file set differs in {base}")
    for name, path in paths.items():
        check(hashlib.sha256(path.read_bytes()).hexdigest() == registered[name], f"Changed file {name}")
    return len(paths)


def verify_evidence():
    print("Checksummed evidence and manifests:", fingerprint(HOME, HOME/"evidence.sha256", inputs=True))


def settlement_paused(d):
    monday = d.weekday() == 0
    return ((d.month == 10 and monday and 8 <= d.day <= 14) or
            (d.month == 11 and (d.day == 11 or (monday and d.day == 12))))


def slots(name):
    kind, pool = name.split(".")
    if kind in ["X", "N"] or name in ["P.add", "P.drop"]:
        return 3
    if kind in ["M", "V", "F"] and pool in HALF:
        return 3 if pool == "core" else 9
    return 1


def up(x):
    return ceil(x*100-1e-9)/100.


def money(t):
    """Infer aggregate order amounts from reported turnover charges."""
    qty, half = int(t["qty"]), HALF.get(t["group"], 2.)
    gross = float(t["gross"])
    total = 10000*float(t["spread"])/half
    buy = (total-gross)/2*(1+half/5000.)
    sell = (total+gross)/2*(1-half/5000.)-float(t["outage_cost"])
    check(qty > 0 and buy > 0 and sell > 0, "Nonpositive trade size")
    near(float(t["spread"]), t["slip"], "Base slippage")
    near(.0025*(total+gross)*int(t["outage"]), t["outage_cost"], "Missing exit penalty")
    check(int(t["entry_min"]) == int(t["decide"])+1 < int(t["exit_plan"]) <= int(t["exit_min"]),
          "Invalid trade clock")

    def commission(leg):
        return up(min(max(1., qty/200.), leg/100.))

    order_fee = up(3e-6*qty)
    sale_fees = up(min(.000195*qty, 9.79))+up(20.6e-6*sell)
    debit = buy+commission(buy)+order_fee
    credit = sell-commission(sell)-order_fee-sale_fees
    near(commission(buy)+commission(sell), t["commission"], "Commission")
    near(2*order_fee+sale_fees, t["regulatory"], "Regulatory fees")
    near(credit-debit, t["pnl"], t["rule"]+" fee reconciliation")
    return debit, credit


def history(period):
    scope = RESULTS/("test" if period == "test" else "validate")
    folder = scope/period
    summary = {(r["rule"], r["scenario"]): r for r in records(scope/"summary.csv") if r["window"] == period}
    names = sorted(k for k, c in summary if c == "base")
    check(len(names) == 42 and len(summary) == 42*12, period+" records")
    transactions = defaultdict(list)
    for t in records(folder/"trades.csv.gz"):
        check(t["window"] == period and t["rule"] in names, "Window mismatch")
        transactions[t["rule"], t["date"]].append(money(t))
    days = list(records(folder/"daily.csv.gz"))
    calendar = [d["date"] for d in days]
    check(calendar == sorted(set(calendar)), "Repeated or unsorted trading dates")
    sessions = [date.fromisoformat(d) for d in calendar]
    count, constrained = 0, 0
    for name in names:
        wealth, unsettled, peak, mdd, returns, active, filled = 30000., 0., 30000., 0., [], 0, 0
        for d, key in zip(days, sessions):
            batch = transactions.pop((name, d["date"]), [])
            if not settlement_paused(key):
                unsettled = 0.
            available = wealth-unsettled
            n = slots(name)
            check(len(batch) <= n, f"Excess orders {name}")
            check(available >= -1e-5, f"Negative settled cash {name}")
            check(all(buy <= available/n+1e-5 for buy, _ in batch), f"Budget exceeded {name} {key}")
            filled += len(batch)
            active += bool(batch)
            constrained += bool(batch and unsettled)
            unsettled += fsum(sell for _, sell in batch)
            net = fsum(sell-buy for buy, sell in batch)
            returns.append(net/wealth)
            near(returns[-1], d[name+"/base"], f"{name} {key}", 2e-10)
            wealth += net
            peak = max(wealth, peak)
            mdd = min(mdd, wealth/peak-1)
        r = summary[name, "base"]
        near(filled, r["trades"], name+" count")
        near(active, r["active"], name+" active")
        near(wealth-30000., r["net_usd"], name+" profit", 2e-5)
        near(mdd*100, r["max_dd_pct"], name+" drawdown")
        near(100*(prod(1+x for x in sorted(returns)[:-5])-1), r["ex_five_pct"], name+" tails")
        if stdev(returns):
            near(sqrt(252)*mean(returns)/stdev(returns), r["sharpe"], name+" Sharpe")
        count += filled
    check(not transactions, "Unrecognized trade dates")
    for (name, variant), row in summary.items():
        growth = fsum(log1p(float(d[name+"/"+variant])) for d in days)
        near(100*expm1(growth), row["total_pct"], name+" "+variant)
        near(100*expm1(growth*252/len(days)), row["cagr_pct"], name+" compound return")
    print(f"{period}: {len(days):,} days, {count:,} base round trips, {constrained} active account-days with unsettled proceeds")
    return summary


def screening(validation, test):
    folder = RESULTS/"test"/"test"
    p = [(float(r["p"]), r["rule"]) for r in records(folder/"inference.csv") if r["family"] == "primary"]
    rows = {r["rule"]: r for r in records(folder/"admission.csv")}
    check(len(p) == len(rows) == 42, "Incomplete gate results")
    largest, passed = 0., []
    for j, (raw, rule) in enumerate(sorted(p)):
        largest = min(1., max(largest, raw*(len(p)-j)))
        y = test[rule, "base"]
        failed = any(int(x["unresolved"]) for (k, _), x in test.items() if k == rule)
        gates = dict(validation=float(validation[rule, "base"]["total_pct"]) > 0,
                     active=int(y["active"]) >= 30, annual=float(y["cagr_pct"]) >= 3,
                     sharpe=float(y["sharpe"] or 0.) >= 1, holm=largest < .05,
                     years=int(y["positive_complete_years"]) >= 2, exits=not failed,
                     ex_five=float(y["ex_five_pct"]) > 0, ex_year=float(y["ex_year_pct"]) > 0)
        for key in ["stress", "late", "stress_late"]:
            gates[key] = float(test[rule, key]["total_pct"]) > 0
        gates["passed"] = all(gates.values())
        check(all(int(rows[rule][k]) == value for k, value in gates.items()), f"Gate mismatch {rule}")
        if gates["passed"]:
            passed.append(rule)
    print("Eligible:", ", ".join(passed) or "none")


def main():
    verify_evidence()
    print("Checksummed files:", fingerprint(RESULTS, HOME/"results.sha256"))
    fingerprint(RESULTS/"validate", RESULTS/"validation.sha256")
    history("develop")
    screening(history("validate"), history("test"))
    print("Cash, trading costs, 1,512 scenario histories and 42 admission decisions checked.")


if __name__ == "__main__":
    main()
