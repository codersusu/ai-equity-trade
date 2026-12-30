"""Audit the published results. Python standard library only, no network.

Default mode checks the accounting identities and the reported decision,
including Holm's adjustment. It cannot certify raw prices or actual fills.
See crossaudit.py to reproduce the ETF path from the retail recording.
"""
from collections import Counter, defaultdict
from csv import DictReader
from hashlib import sha256
from math import isclose, prod, sqrt
from pathlib import Path
from statistics import fmean, stdev

DIRECTORY = Path(__file__).resolve().parent / "results"
PREVIEW = "6ef0b85820e22c24e789dec1fcae3558a29ff1dc73fde6037c0e8a5a9def7ffe"
REGISTERED = ({"A."+x for x in "FGHRV"} | {"B.S", "B.L"} |
              {f"B.{x}.{s}" for x in "GH" for s in ("IWM", "QQQ", "SPY")} |
              {"C."+x for x in "XYZ"} |
              {f"D.{x}.{s}" for x in "UD" for s in
               ("SPY", "IWM", "QQQ", "1321.T", "2800.HK", "STW.AX", "ISF.L", "XIU.TO", "EXS1.DE")})


def read(name):
    with (DIRECTORY / (name+".csv")).open(encoding="utf-8", newline="") as f:
        return list(DictReader(f))


def check(ok, *message):
    if not ok:
        raise ValueError(message)


def close(x, y, *context):
    check(isclose(float(x), float(y), abs_tol=2e-7, rel_tol=2e-7), *context, x, y)


def indexed(rows, *keys):
    result = {}
    for row in rows:
        k = tuple(row[key] for key in keys)
        k = k[0] if len(k) == 1 else k
        check(k not in result, "duplicate", k)
        result[k] = row
    return result


def total(r):
    return 100 * (prod(1+y for y in r) - 1)


def metrics(r):
    wealth, peak, dd = 1., 1., 0.
    for y in r:
        wealth *= 1+y
        peak = max(peak, wealth)
        dd = min(dd, wealth / peak - 1)
    return dict(total_pct=(wealth-1)*100, cagr_pct=100*(wealth**(252/len(r))-1),
                days=len(r), mean_day_bp=1e4*fmean(r), max_dd_pct=dd*100,
                sharpe=fmean(r)*sqrt(252)/stdev(r) if stdev(r) else None,
                best_day_pct=max(r)*100, worst_day_pct=min(r)*100)


def verify():
    # Ignore line ending conversions on different Git clients.
    lines = (DIRECTORY / "periods.csv").read_text(encoding="utf-8").splitlines()
    preview = "".join(s+"\n" for s in lines if s.split(",")[1] != "holdout")
    check(sha256(preview.encode()).hexdigest() == PREVIEW, "pre-test digest")
    summary = indexed(read("holdout"), "rule")
    stages = indexed(read("periods"), "rule", "period")
    scenarios = indexed(read("stress"), "rule", "scenario")
    years = indexed(read("years"), "rule", "period", "year")
    ci = indexed(read("uncertainty"), "rule", "block")
    cost = indexed(read("costs"), "rule")
    check(set(summary) == REGISTERED and len(summary) == 34 and len(stages) == 102, "coverage")
    daily, orders = defaultdict(list), defaultdict(list)
    for row in read("daily"):
        daily[row["rule"]].append(row)
    for row in read("orders"):
        orders[row["rule"], row["date"]].append(row)
    check(set(daily) == REGISTERED, "daily coverage")
    misses = Counter(row["rule"] for row in read("missed"))
    max_p, n_orders, passed = 0., 0, []
    for rank, (name, h) in enumerate(sorted(summary.items(), key=lambda item: float(item[1]["p"]))):
        max_p = min(1., max(max_p, float(h["p"]) * (len(summary)-rank)))
        close(max_p, h["holm_p"], name, "Holm")
        for field in ("low_bp", "high_bp", "p"):
            close(h[field], ci[name, "20"][field], name, field)
        for scenario in ("stress", "frictionless", "late", "stress_late", "price_only",
                         "no_commission", "10k", "half_size", "then_settlement", "outage_5pct",
                         "5s", "300s"):
            if h[scenario+"_pct"]:
                close(h[scenario+"_pct"], scenarios[name, scenario]["total_pct"], name, scenario)
        valid = stages[name, "validation"]
        close(h["validation_pct"], valid["total_pct"], name, "validation")
        rows = daily[name]
        r = [float(z["ret"]) for z in rows]
        dates = [z["date"] for z in rows]
        check(dates == sorted(set(dates)), name, "date order")
        s = stages[name, "holdout"]
        check((dates[0], dates[-1]) == (s["first"], s["last"]), name, "dates")
        for label in ("trades", "active", "signals", "unresolved", "missed", "net_bp",
                      "gross_bp", "win_pct", "mean_exposure_pct"):
            close(h[label], s[label], name, label)
            close(h[label], scenarios[name, "base"][label], name, label)
        for label, value in metrics(r).items():
            for record in (h, s, scenarios[name, "base"]):
                close(record[label], value, name, label)
        close(h["mean_exposure_pct"], 100*fmean(float(z["exposure"]) for z in rows), name)
        close(h["active"], sum(int(z["fills"])>0 for z in rows), name, "active")
        close(h["signals"], sum(int(z["orders"]) for z in rows), name, "signals")
        close(h["trades"], sum(int(z["fills"]) for z in rows), name, "fills")
        close(h["missed"], misses[name], name, "misses")
        close(h["signals"], int(h["trades"])+misses[name], name, "orders")
        by_year = defaultdict(list)
        fills = []
        for z, x in zip(rows, r):
            day = z["date"]
            by_year[day[:4]].append(x)
            check(0 <= int(z["fills"]) <= int(z["orders"]) <= (3 if name[0] == "C" else 1),
                  name, day, "quantity")
            check(0 <= float(z["exposure"]) <= 1, name, day, "exposure")
            if int(z["fills"]) == 0:
                check(x == float(z["exposure"]) == 0, name, day, "inactive")
            if name[0] == "D":
                continue
            t = orders.pop((name, day), [])
            check(len(t) == int(z["fills"]) == len(set(a["symbol"] for a in t)), name, day)
            close(x, sum(float(a["contribution"]) for a in t), name, day, "contribution")
            for a in t:
                check(0 < int(a["qty"]) and
                      60*int(a["decision_min"]) < int(a["entry_sec"]) < int(a["exit_sec"]) <= 23400,
                      name, day, "timing")
                check(float(a["net_bp"]) < float(a["gross_bp"]), name, day, "costs")
            fills.extend(t)
        if name[0] != "D":
            n_orders += len(fills)
            close(h["unresolved"], sum(int(z["outage"]) for z in fills), name)
            close(h["win_pct"], 100*fmean(float(z["net_bp"]) > 0 for z in fills), name)
            for label in ("gross_bp", "net_bp"):
                close(h[label], fmean(float(z[label]) for z in fills), name, label)
            close(300*total(r), cost[name]["net_total_usd"], name, "net dollars")
            c = cost[name]
            fee = sum(float(c[k+"_bp"]) for k in ("commission","regulatory","spread","slip","outage_cost"))
            check(abs(float(c["gross_bp"])-fee-float(c["pnl_bp"])) < 2e-5, name, "cost bridge")
        for y, part in by_year.items():
            for k, v in metrics(part).items():
                a = years[name, "holdout", y][k]
                if v is not None:
                    close(a, v, name, y, k)
                else:
                    check(a == "", name, y, k)
        best = max(by_year, key=lambda y: total(by_year[y]))
        check(h["best_year"] == best, name, "best year")
        if len(by_year)>1:
            close(h["ex_best_year_pct"], total(x for y, p in by_year.items() if y != best for x in p), name)
        close(h["ex_top_day_pct"], total(sorted(r)[:-1]), name, "drop one")
        close(h["ex_top5_pct"], total(sorted(r)[:-5]), name, "drop five")
        required = dict(in_scope=name[0] in "AB", validation=float(valid["total_pct"]) > 0,
                        activity=int(h["active"])>=100, annual=float(h["cagr_pct"])>=3,
                        sharpe=float(h["sharpe"])>=1, family=max_p<.05,
                        cost=float(h["stress_pct"])>0, delay=float(h["late_pct"] or 0)>0,
                        top_days=float(h["ex_top5_pct"])>0,
                        top_year=float(h["ex_best_year_pct"] or 0)>0,
                        exit_known=int(h["unresolved"])==0)
        failed = ",".join(k for k, yes in required.items() if not yes)
        check(failed == h["failed"] and h["advance"] == str(not failed), name, "decision")
        if not failed:
            passed.append(name)
    check(not orders, "unreconciled orders")
    print("Preliminary digest matches. Reconciled", len(summary), "holdouts,",
          sum(map(len, daily.values())), "rule-days and", n_orders, "US round trips.")
    print("Frictionless positive", sum(float(h["frictionless_pct"])>0 for h in summary.values()),
          "base positive", sum(float(h["total_pct"])>0 for h in summary.values()),
          "eligible", passed)


if __name__ == "__main__":
    verify()
