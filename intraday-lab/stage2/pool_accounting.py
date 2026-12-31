"""Separate changes in the asset move, position size, trading days and costs.

An accounting identity on released orders, not a resimulation. Read-only,
offline and dependency-free. Default output is nine CSV rows. Pass --daily
to show the calculation on each exchange date, including zero-trade dates.
"""
import argparse
import csv
from dataclasses import dataclass
import gzip
from math import fsum, isclose
from pathlib import Path
import sys

RESULTS = Path(__file__).resolve().parent/"results"
HALF = {"core": .5, "sector": 1., "industry": 1.5, "style": 1., "overseas": 1.5}
RULES = ("B.3", "B.12", "B.30", "B.39")
PARTS = ("move_bp", "weight_bp", "unpaired_gross_bp", "cost_bp", "net_bp")


def records(file):
    with (gzip.open if file.suffix == ".gz" else open)(file, "rt", encoding="utf-8", newline="") as src:
        yield from csv.DictReader(src)


def close(x, y):
    if not isclose(x, float(y), abs_tol=2e-7, rel_tol=2e-9):
        raise ValueError(f"{x} differs from {y}")


@dataclass(frozen=True)
class Leg:
    symbol: str = ""
    qty: int = 0
    weight: float = 0.
    move: float = 0.      # own pre-friction return in bp, only defined on filled legs
    costs: float = 0.     # costs in bp of account equity
    net: float = 0.       # net in bp of account equity
    unknown: int = 0


def leg(row, nav):
    if row is None:
        return Leg()
    assert int(row["qty"]) > 0 and int(row["entry_min"]) == 61
    gross, pnl = float(row["gross"]), float(row["pnl"])
    # The spread charge applies to the absolute entry plus exit notionals.
    total = float(row["spread"])*1e4/HALF[row["group"]]
    entry = (total-gross)/2.
    costs = fsum(float(row[k]) for k in ("spread", "slip", "commission", "regulatory", "outage_cost"))
    assert 0 < entry < nav and costs >= 0
    close(gross/entry*1e4, row["gross_bp"])
    close(pnl/entry*1e4, row["net_bp"])
    close(gross-costs, pnl)
    close(pnl/nav, row["contribution"])
    return Leg(row["symbol"], int(row["qty"]), entry/nav, gross/entry*1e4,
               costs/nav*1e4, pnl/nav*1e4, int(row["outage"]))


def split(a, b):
    # The left-hand side is always the larger candidate pool.
    if a.qty and b.qty:
        move = .5*(a.weight+b.weight)*(a.move-b.move)
        weight = .5*(a.move+b.move)*(a.weight-b.weight)
        other = 0.
        group = "both"
    else:
        move = weight = 0.
        other = a.weight*a.move-b.weight*b.move
        group = "left_only" if a.qty else "right_only" if b.qty else "neither"
    cost, net = b.costs-a.costs, a.net-b.net
    close(fsum([move, weight, other, cost]), net)
    return dict(group=group, move_bp=move, weight_bp=weight,
                unpaired_gross_bp=other, cost_bp=cost, net_bp=net)


def daily(period):
    directory = RESULTS/("test" if period == "test" else "validate")/period
    orders = {}
    for r in records(directory/"trades.csv.gz"):
        if r["rule"] in RULES:
            key = r["date"], r["rule"]
            assert key not in orders
            orders[key] = r
    wealth = dict.fromkeys(RULES, 30000.)
    for line in records(directory/"daily.csv.gz"):
        date = line["date"]
        legs = {}
        for rule, nav in wealth.items():
            pos = leg(orders.pop((date, rule), None), nav)
            close(pos.net, float(line[rule+"/base"])*1e4)
            wealth[rule] = nav*(1+pos.net/1e4)
            legs[rule] = pos
        b = legs["B.3"]
        for rule in RULES[1:]:
            a = legs[rule]
            yield dict(window=period, rule=rule, date=date, lhs=a.symbol, rhs=b.symbol,
                       lhs_qty=a.qty, rhs_qty=b.qty, lhs_weight_pct=100*a.weight,
                       rhs_weight_pct=100*b.weight, lhs_move_bp=a.move if a.qty else None,
                       rhs_move_bp=b.move if b.qty else None, unknown=a.unknown+b.unknown,
                       **split(a, b))
    assert not orders


def check_group(rows, r):
    assert len(rows) == int(r["sessions"])
    for side in ("lhs", "rhs"):
        assert sum(bool(t[side]) for t in rows) == int(r[side+"_trades"])
        if rows:
            close(fsum(t[side+"_weight_pct"] for t in rows)/len(rows), r[side+"_avg_invested_pct"])
    close(fsum(t["net_bp"] for t in rows), r["sum_net_delta_bp"])
    close(-fsum(t["cost_bp"] for t in rows), r["sum_extra_cost_bp"])
    close(fsum(t[k] for t in rows for k in PARTS[:3]), r["sum_gross_delta_bp"])


def reconcile(window, rule, rows):
    pair = rule+" vs B.3"
    groups = {r["group"]: r for r in records(RESULTS/"test/pool_effect.csv")
              if r["window"] == window and r["pair"] == pair}
    assert set(groups) == {"all", "both", "left_only", "right_only", "neither"}
    for name, record in groups.items():
        check_group([r for r in rows if name == "all" or r["group"] == name], record)
    both = [r for r in rows if r["group"] == "both"]
    different = [r for r in both if r["lhs"] != r["rhs"]]
    overlap = [v for v in records(RESULTS/"test/pool_overlap.csv")
               if v["window"] == window and v["pair"] == pair]
    assert len(overlap) == 1 and int(overlap[0]["common"]) == len(both)-len(different)
    best = max(rows, key=lambda a: a["net_bp"])
    worst = min(rows, key=lambda a: a["net_bp"])
    return dict(window=window, rule=rule, sessions=len(rows), both=len(both),
                changed=len(different), changed_ahead=sum(r["net_bp"] > 0 for r in different),
                unknown=sum(r["unknown"] for r in rows),
                **{k: fsum(r[k] for r in rows)/len(rows) for k in PARTS},
                best=best["date"], best_net_bp=best["net_bp"],
                worst=worst["date"], worst_net_bp=worst["net_bp"])


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--daily", action="store_true", help="show the individual dates")
    args = cli.parse_args()
    output = []
    for period in ("develop", "validate", "test"):
        all_days = list(daily(period))
        for rule in RULES[1:]:
            rows = [r for r in all_days if r["rule"] == rule]
            totals = reconcile(period, rule, rows)
            output.extend(rows if args.daily else [totals])
    writer = csv.DictWriter(sys.stdout, fieldnames=output[0].keys(), lineterminator="\n")
    writer.writeheader()
    for row in output:
        writer.writerow({k: format(v, ".12g") if isinstance(v, float) else v for k, v in row.items()})


if __name__ == "__main__":
    main()
