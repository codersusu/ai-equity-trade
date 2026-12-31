"""Measure observed drawdowns in the existing accounts. No new orders.

Invoked by raw_tickets.py --run --risk. At each minute end use only
contemporaneous closes, never stale prices or the extrema of an OHLC bar.
Unconfirmed exits are not filled; the original marked value less the
original penalty enters at the final accounting step. All day records use
dimensionless decimal changes measured from the preceding account close.
"""
from collections import defaultdict
import csv
import gzip
import io
import math
from pathlib import Path

import numpy as np

from quick_check import HALF, money, near, up


FIELDS = ("window rule date fills scheduled observed close low high drawdown "
          "low_min high_min peak_min trough_min").split()
DAYS_FILE = Path(__file__).resolve().parent/"mark_checks.csv.gz"


def scalar(legs, nav):
    """Second construction: a cash account plus the open inventory.

    Reconstruct entry cost from the original quote proxy, commission and
    per-share fees. Once closed, use the published trade P&L directly.
    """
    base = []
    for t, source in legs:
        start, stop, qty = int(t["entry_min"]), int(t["exit_min"]), int(t["qty"])
        entry = qty*source[start][0]
        principal = entry*(1+HALF.get(t["group"], 2.)*.0002)
        debit = principal+up(min(max(1., qty/200.), principal*.01))+up(.000003*qty)
        near(debit, money(t)[0], "purchase cost")
        base.append((start, stop, debit, float(t["pnl"]), qty, source))
    low = high = 1.
    dd = 0.
    n = count = 0
    for m in range(min(x[0] for x in base), 391):
        cash, inventory = nav, 0.
        held = missing = False
        for start, end, debit, pnl, qty, source in base:
            if m >= end:
                cash += pnl
            elif m >= start:
                held = True
                cash -= debit
                if m in source:
                    inventory += qty*source[m][1]
                else:
                    missing = True
        n += int(held)
        if missing:
            continue
        count += int(held)
        value = (cash+inventory)/nav
        low = min(value, low)
        high = max(value, high)
        dd = min(value/high-1, dd)
    return n, count, value-1, low-1, high-1, dd


def measure(legs):
    # Array 0 = previous close, 1..390 = ends of minutes 0..389,
    # 391 = accounting close including any unconfirmed exit.
    nav = float(legs[0][0]["opening_nav"])
    change = np.zeros(392)
    held = np.zeros(392, dtype=bool)
    for t, quotes in legs:
        assert float(t["opening_nav"]) == nav
        first, end = int(t["entry_min"]), int(t["exit_min"])
        assert 0 < first < end <= 390
        q = int(t["qty"])
        debit, credit = money(t)
        close = np.full(390, np.nan)
        for k, (_, price, _) in quotes.items():
            close[k] = price
        change[first+1:end+1] += q*close[first:end]-debit
        held[first+1:end+1] = True
        change[end+1:] += credit-debit
    finite = np.isfinite(change)
    assert finite[~held].all()
    ids = np.flatnonzero(finite)
    gross = 1+change[ids]/nav
    assert (gross > 0).all()
    peak = np.maximum.accumulate(gross)
    draw = gross/peak-1.
    bottom = int(np.argmin(draw))
    top = int(np.argmax(gross[:bottom+1]))
    a, b = int(np.argmin(gross)), int(np.argmax(gross))
    metrics = (int(held.sum()), int((held & finite).sum()), gross[-1]-1,
               gross[a]-1, gross[b]-1, draw[bottom])
    n, count, *independent = scalar(legs, nav)
    assert (n, count) == metrics[:2]
    for v, w in zip(independent, metrics[2:], strict=True):
        if not math.isclose(v, w, abs_tol=2e-10, rel_tol=1e-9):
            raise ValueError((legs[0][0]["date"], legs[0][0]["rule"], v, w))
    return (*metrics, *(int(ids[j])-1 for j in (a, b, top, bottom)))


def save_month(month, tickets, bars, folder):
    groups = defaultdict(list)
    for t in tickets:
        if "reason" not in t:
            key = t["window"], t["rule"], t["date"]
            assert t["date"].startswith(month)
            groups[key].append((t, bars[t["date"], t["symbol"]]))
    target = folder/(month+".marks.csv")
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(FIELDS)
    for key in sorted(groups):
        legs = sorted(groups[key], key=lambda x: x[0]["symbol"])
        numbers = measure(legs)
        writer.writerow([*key, len(legs), *(format(n, ".12g") for n in numbers)])
    data = buf.getvalue()
    if DAYS_FILE.exists():
        with gzip.open(DAYS_FILE, "rt", encoding="utf-8", newline="") as src:
            reference = next(src)+"".join(line for line in src if line.split(",", 3)[2].startswith(month))
        assert reference == data, month
    target.write_text(data, encoding="utf-8")


def assemble(folder):
    """Check all independent monthly traces before combining daily evidence."""
    import json
    from quick_check import records
    from raw_tickets import PINS
    expected = list(records(PINS))
    assert len(expected) == 136 and len(set(t["month"] for t in expected)) == len(expected)
    header = ",".join(FIELDS)+"\n"
    buf = io.StringIO(newline="")
    buf.write(header)
    for pin in sorted(expected, key=lambda x: x["month"]):
        stamp = pin["month"]
        details = json.loads((folder/(stamp+".json")).read_text())
        assert {k: str(v) for k, v in details.items()} == pin, stamp
        segment = (folder/(stamp+".marks.csv")).read_text(encoding="utf-8")
        assert segment.startswith(header)
        rows = list(csv.DictReader(io.StringIO(segment)))
        assert all(r["date"].startswith(stamp) for r in rows)
        assert sum(int(r["fills"]) for r in rows) == int(pin["fills"])
        buf.write(segment[len(header):])
    return buf.getvalue().encode("utf-8")


if __name__ == "__main__":
    import argparse
    import hashlib
    if not __debug__:
        raise RuntimeError("Run without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, default=DAYS_FILE.parent/".cache/ticket_audit")
    cli.add_argument("--out", type=Path, help="Optional fresh .csv.gz file")
    args = cli.parse_args()
    payload = assemble(args.source)
    sink = io.BytesIO()
    with gzip.GzipFile(filename="", fileobj=sink, mode="wb", mtime=0) as writer:
        writer.write(payload)
    if DAYS_FILE.exists():
        assert gzip.decompress(DAYS_FILE.read_bytes()) == payload
    if args.out:
        with args.out.open("xb") as target:
            target.write(sink.getvalue())
    print(payload.count(b"\n")-1, "active account-days. Uncompressed SHA-256",
          hashlib.sha256(payload).hexdigest())
