"""Dollar and cost sensitivity to unfilled entries, §38. Standard library only.

Run python3 -I -S fill_bounds.py --verify on the archived accounts. Exact
finite-population moments conditional on the trades that already occurred.
No assumption that orders would actually have the selected fill rate.
"""
import argparse
from collections import defaultdict
import csv
import gzip
import io
import math
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent/"results"
HALF = {"core": .5, "sector": 1., "style": 1., "industry": 1.5, "overseas": 1.5}


class Line(NamedTuple):
    net: float
    amount: float  # gross dollars bought plus gross dollars sold
    friction: float  # spread and slippage, excluding fixed charges


def read(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as src:
        yield from csv.DictReader(src)


def close(x, y, tol=1e-5):
    if not math.isclose(x, float(y), abs_tol=tol, rel_tol=1e-8):
        raise ValueError(f"{x} differs from {y}")


def order(t):
    x = float(t["pnl"])
    gross = float(t["gross"])
    price_cost = float(t["spread"])+float(t["slip"])
    fixed = math.fsum(float(t[k]) for k in ("regulatory", "commission", "outage_cost"))
    close(x, gross-fixed-price_cost)
    bp = float(t["gross_bp"])
    if abs(bp) < 1e-7:
        gross, bp = x, float(t["net_bp"])
    # The public ledger omits the absolute fill prices. Recover dollars from
    # profit and the corresponding return on entry notional, including flats.
    volume = 2*gross*10000/bp+float(t["gross"])
    if volume <= 0:
        raise ValueError("Nonpositive two-sided notional")
    close(volume*HALF.get(t["group"], 2.)/10000, t["spread"])
    return Line(x, volume, price_cost)


def total(rows):
    return Line(*(math.fsum(v[i] for v in rows) for i in range(3)))


def bps(x, volume):
    return x*10000/volume if volume else None


def cost(t):
    return bps(t.net+t.friction, t.amount)


def minimum(ordered, net):
    """Minimum skipped count sufficient to eliminate the dollar profit."""
    if net <= 1e-7:
        return 0
    partial = 0.
    for i, t in enumerate(ordered, 1):
        partial += t.net
        if partial >= net-1e-7:
            return i
    raise ValueError("Inconsistent subtotal")


def random_remaining(pnl, k):
    """Omit k of n, simple random sample without replacement, no refitting."""
    n = len(pnl)
    if not 0 <= k <= n:
        raise ValueError("Bad sample size")
    if k == n:
        return 0., 0.
    mu = math.fsum(pnl)/n
    s2 = math.fsum((v-mu)**2 for v in pnl)/(n-1) if n > 1 else 0.
    return (n-k)*mu, math.sqrt(k*(n-k)/n*s2)


def bounds(rows, label, base, sensitivity):
    ordered = sorted(rows, key=lambda a: -a.net)
    n = len(ordered)
    nm = minimum(ordered, base["net_usd"])
    base["min_lost_"+label] = nm
    base["min_"+label+"_pct"] = 100*nm/n if n else None
    for target in (1, 5, 10):
        k = (target*n+99)//100
        expected, sd = random_remaining([t.net for t in ordered], k)
        extreme = total(ordered[k:])
        close(extreme.net+total(ordered[:k]).net, base["net_usd"])
        if extreme.net > expected+1e-6 or (extreme.net <= 1e-7) != (k >= nm):
            raise ValueError("Inconsistent adversarial ordering")
        sensitivity.append(dict(window=base["window"], rule=base["rule"], unit=label, units=n,
                                target_pct=target, omitted=k, actual_pct=100*k/n if n else None,
                                expected_usd=expected, random_sd_usd=sd, worst_usd=extreme.net,
                                worst_break_even_side_bp=cost(extreme),
                                worst_spare_side_bp=bps(extreme.net, extreme.amount)))


def evaluate(root):
    accounts, omissions = [], []
    for period in ("develop", "validate", "test"):
        loc = root/("test" if period == "test" else "validate")
        canonical = {r["rule"]: r for r in read(loc/"summary.csv")
                     if r["window"] == period and r["scenario"] == "base"}
        by_rule = defaultdict(lambda: defaultdict(list))
        for t in read(loc/period/"trades.csv.gz"):
            if t["window"] != period or t["rule"] not in canonical:
                raise ValueError("Bad window or rule")
            by_rule[t["rule"]][t["date"]].append(order(t))
        for rule, r in sorted(canonical.items()):
            dates = by_rule[rule]
            orders = [t for g in dates.values() for t in g]
            days = [total(v) for v in dates.values()]
            t = total(orders)
            close(len(orders), r["trades"])
            close(len(days), r["active"])
            close(t.net, r["net_usd"])
            if orders:
                close(cost(t), r["break_even_side_bp"])
                close(total(days).amount, t.amount)
            row = dict(window=period, rule=rule, orders=len(orders), active=len(days),
                       net_usd=t.net, two_sided_usd=t.amount, break_even_side_bp=cost(t),
                       applied_side_bp=bps(t.friction, t.amount), spare_side_bp=bps(t.net, t.amount))
            bounds(orders, "order", row, omissions)
            bounds(days, "day", row, omissions)
            accounts.append(row)
    if len(accounts) != 126 or len(omissions) != 756:
        raise ValueError("Incomplete coverage")
    return accounts, omissions


def table(rows):
    dst = io.StringIO(newline="")
    writer = csv.DictWriter(dst, rows[0], lineterminator="\n")
    writer.writeheader()
    for r in rows:
        writer.writerow({k: format(v, ".11g") if isinstance(v, float) else v for k, v in r.items()})
    return dst.getvalue().encode("utf-8")


def evidence(root, accounts):
    """Same fixed baseline orders, same timestamps. No imputed prices."""
    data = defaultdict(list)
    for r in read(root/"test"/"four_trips.csv.gz"):
        data[r["rule"]].append(r)
    result = []
    for account in accounts:
        if account["window"] != "test" or account["net_usd"] <= 0:
            continue
        rule = account["rule"]
        rows = sorted(data[rule], key=lambda v: (-float(v["original_usd"]), v["date"], v["symbol"]))
        k = account["min_lost_order"]
        close(len(rows), account["orders"])
        def money(seq, key="original_usd"):
            return math.fsum(float(o[key]) for o in seq)
        close(money(rows), account["net_usd"])
        if money(rows[k:]) > 1e-6 or money(rows[k-1:]) <= 0.:
            raise ValueError(f"{rule} subset mismatched")
        for label, obs in (("highest", rows[:k]), ("remaining", rows[k:])):
            a = [o for o in obs if o["first_usd"]]
            q = [o for o in a if int(o["enough12"])]
            rest = [o for o in obs if not int(o["enough12"])]
            close(money(obs), money(q)+money(rest))
            result.append(dict(rule=rule, subset=label, orders=len(obs), paired=len(a),
                               enough12=len(q), enough60=sum(int(o["enough60"]) for o in a),
                               single_qty12=sum(int(o["single_qty12"]) for o in a),
                               single_qty60=sum(int(o["single_qty60"]) for o in a),
                               original_usd=money(obs), enough12_usd=money(q), other_usd=money(rest),
                               paired_usd=money(a), first_usd=money(a, "first_usd") if a else None,
                               last_usd=money(a, "last_usd") if a else None,
                               stress_usd=money(a, "stress_usd") if a else None))
    if len(result) != 22:
        raise ValueError("Missing profitable account")
    return result


def run(root=ROOT, verify=False):
    accounts, omissions = evaluate(root)
    for name, result in [("fill_bounds", accounts), ("missed_entries", omissions),
                         ("missed_evidence", evidence(root, accounts))]:
        f = root/"test"/(name+".csv")
        data = table(result)
        if verify:
            if data != f.read_bytes():
                raise ValueError(f"{f} differs")
        else:
            f.write_bytes(data)
        print(name, len(result), "rows", "verified" if verify else "written")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=ROOT)
    cli.add_argument("--verify", action="store_true")
    args = cli.parse_args()
    run(args.out, args.verify)
