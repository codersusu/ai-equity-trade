"""Read-only drill-down for the released baseline portfolios.

Join existing evidence only. No raw prices, signals or new decisions.
The compact arrays are decoded in explorer.html.in by dayView().
"""
from collections import defaultdict
from math import fsum, isclose
import re

from quick_check import HALF, HOME, RESULTS, records


def code(row):
    return row["date"], row["symbol"]


def matched_reports():
    levels = {}
    for r in records(RESULTS/"test/four_trips.csv.gz"):
        key = r["rule"], *code(r)
        assert key not in levels
        if not (r["entry_lag"] and r["exit_lag"]):
            level = 0  # one or both minutes unobserved
        elif int(r["enough12"]):
            level = 3
        elif int(r["enough60"]):
            level = 2
        else:
            level = 1  # both minutes observed but insufficient quantity
        levels[key] = (level, int(r["qty"]), float(r["original_usd"]))
    assert len(levels) == 25597
    return levels


def ticket(r, reports, events):
    """Fees, timing, participation, and (where independently checked) filing time."""
    ticker = r["symbol"]
    assert re.fullmatch(r"[A-Z.-]+", ticker)
    if "reason" in r:
        return [ticker, 0, int(r["entry_min"]), r["reason"]]
    size = int(r["qty"])
    net = float(r["pnl"])
    charge = fsum(float(r[k]) for k in ("commission", "regulatory", "spread", "slip", "outage_cost"))
    assert size > 0 and isclose(float(r["gross"])-charge, net, abs_tol=1e-6)
    exit_min = int(r["exit_min"])
    assert (exit_min == 390) == (r["sell_pct"] == "") == bool(int(r["outage"]))
    entry = (float(r["spread"])*1e4/HALF.get(r["group"], 2.)-float(r["gross"]))/2
    assert entry > 0 and isclose(net/entry*1e4, float(r["net_bp"]), abs_tol=1e-6)
    row = [ticker, size, int(r["entry_min"]), exit_min, int(r["exit_plan"]),
           round(net, 6), round(charge, 6), round(float(r["buy_pct"]), 5),
           round(float(r["sell_pct"]), 5) if r["sell_pct"] else None, None, None, entry]
    if r["window"] == "test":
        level, n, amount = reports.pop((r["rule"], *code(r)))
        assert n == size and isclose(amount, net, abs_tol=1e-6)
        row[9] = level
    if r["rule"] == "N.up":
        time, accession = events.pop((r["window"], *code(r)))
        assert r["event"] == accession
        row[10] = time
    return row


def window(name, rules, marks, reports, events):
    source = RESULTS/("test" if name == "test" else "validate")/name
    groups = defaultdict(list)
    for filename in ("trades", "missed"):
        for r in records(source/(filename+".csv.gz")):
            assert r["window"] == name and r["rule"] in rules
            groups[r["rule"], r["date"]].append(ticket(r, reports, events))
    books = {k: {} for k in rules}
    capital = dict.fromkeys(rules, 30000.)
    for daily in records(source/"daily.csv.gz"):
        day = daily["date"]
        for rule in rules:
            change = float(daily[rule+"/base"])
            plans = groups.pop((rule, day), [])
            if not plans:
                assert change == 0
                continue
            assert len({t[0] for t in plans}) == len(plans)
            filled = [t for t in plans if t[1]]
            nav = capital[rule]
            net = fsum(t[5] for t in filled)
            assert isclose(net, nav*change, abs_tol=1e-5)
            for t in filled:
                # Show percentage of equity before today's trading, not price.
                t[11] = round(100*t[11]/nav, 5)
            assert fsum(t[11] for t in filled) <= 100.0001
            mark = marks.pop((name, rule, day), None)
            assert (mark is None) == (not filled)
            obs = None
            if mark:
                assert len(filled) == int(mark["fills"])
                assert isclose(change, float(mark["close"]), abs_tol=1e-10)
                obs = [*(round(100*float(mark[c]), 6) for c in ("low", "high", "drawdown")),
                       int(mark["observed"]), int(mark["scheduled"])]
            # Daily percentage, previous equity, synchronized marks, and orders.
            books[rule][day] = [round(100*change, 7), round(nav, 4), obs, sorted(plans)]
            capital[rule] = nav*(1+change)
    assert not groups and all(books.values())
    return books


def ledger(stages, rules):
    reports = matched_reports()
    events = {(r["window"], *code(r)): (r["detail_et"], r["accession"])
              for r in records(RESULTS/"test/accepted_trades.csv.gz") if r["batch"] == "primary"}
    assert len(events) == 1718
    marks = {(r["window"], r["rule"], r["date"]): r for r in records(HOME/"mark_checks.csv.gz")}
    assert len(marks) == 35501
    books = {key: window(key, rules, marks, reports, events) for key in stages}
    assert not events and not reports and not marks
    assert sum(len(a[3]) for b in books.values() for w in b.values() for a in w.values()) == 89036
    return books
