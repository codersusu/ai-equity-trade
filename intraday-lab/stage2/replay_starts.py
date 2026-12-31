"""Restart the frozen primary accounts at each complete 12/24-month start.

This optional check needs the pinned local primary panel. It reads no new
market data and never recalibrates the signals or changes the main study.
Run 'python3 -I -S start_dates.py' for the separate, offline ledger check.
"""
import argparse
import csv
import gzip
import hashlib
import io
import math
from pathlib import Path
import sys

import numpy as np
import pandas as pd

from inputs import CACHE, HOME
from ledger import CAL, due, replay_days, slots_for, window_days
from panels import read_panel

TABLE = HOME/"start_checks.csv.gz"
FIELDS = ("window rule scenario months start end sessions plans trades missed unresolved "
          "gross_usd costs_usd net_usd fresh_pct carried_pct cash_pct").split()
CASES = ("base", "stress_late")


def panel(path):
    pins = dict(line.split("  ", 1)[::-1] for line in (HOME/"local_run.sha256").read_text().splitlines())
    if hashlib.sha256(path.read_bytes()).hexdigest() != pins["test/primary.parquet"]:
        raise ValueError("Wrong primary panel")
    return read_panel(path)


def grid(labels, width):
    """Include both boundary months. A start on the final possible date is valid."""
    if width <= 0 or len(labels) != len(set(labels)):
        raise ValueError("Invalid grid")
    for first in range(len(labels)-width+1):
        yield labels[first], labels[first+width-1]


def interest(table, start, end):
    # The account exists only from the first trading day of the first month.
    # No interest is credited from the previous month to that day.
    part = table.loc[start:end]
    return math.prod(part.rest_100)*math.prod(part.first_100.iloc[1:])-1


def restart(orders, indices, rule, case, settlements):
    book = replay_days(orders, slots_for(rule), case, CAL.dates, indices, settlements)
    fills = book.trades
    gross = float(fills.gross.sum())
    costs = sum(float(fills[k].sum()) for k in ("commission", "regulatory", "spread", "slip", "outage_cost"))
    net = float(book.daily.pnl.sum())
    assert abs(gross-costs-net) < 1e-6
    assert abs(book.daily.nav.iloc[-1]+book.daily.pnl.iloc[-1]-30_000-net) < 1e-6
    assert book.daily.nav.iloc[0] == book.daily.settled.iloc[0] == 30_000
    assert len(book.daily) == len(indices)
    assert int(book.daily.orders.sum()) == len(fills)+len(book.missed)
    return (len(fills)+len(book.missed), len(fills), len(book.missed),
            int(fills.outage.sum()), gross, costs, net, net/300)


def lines(source):
    raw = panel(source)
    settlements = due(False)
    master = HOME/"results"
    rates = pd.read_csv(master/"test/cash_months.csv", index_col="month", float_precision="round_trip")
    assert len(raw) == 42 and rates.index.is_unique
    for segment in ("develop", "validate", "test"):
        folder = master/("test" if segment == "test" else "validate")/segment
        daily = pd.read_csv(folder/"daily.csv.gz", index_col=0, parse_dates=True, float_precision="round_trip")
        days = window_days(segment)
        assert np.array_equal(CAL.dates[days], daily.index)
        tags = daily.index.strftime("%Y-%m")
        months = tags.unique().tolist()
        assert months == rates.index[rates.window == segment].tolist()
        periods = []
        for horizon in (12, 24):
            for m, n in grid(months, horizon):
                use = np.flatnonzero((tags >= m) & (tags <= n))
                selected = days[use]
                cash = 100*interest(rates, m, n)
                prior = (1.+daily.iloc[use]).prod(axis=0).sub(1).mul(100)
                periods.append((horizon, tags[use[0]], selected, cash, prior))
        for rule, seq in sorted(raw.items()):
            for case in CASES:
                for horizon, month, selected, cash, prior in periods:
                    nav = prior[rule+"/"+case]
                    metrics = restart(seq, selected, rule, case, settlements)
                    if month == months[0]:
                        assert abs(metrics[-1]-nav) < 1e-7
                    begin = CAL.dates[selected[0]].date().isoformat()
                    end = CAL.dates[selected[-1]].date().isoformat()
                    yield [segment, rule, case, horizon, begin, end, len(selected),
                           *metrics[:4], *(f"{v:.9f}" for v in (*metrics[4:], nav, cash))]
        print(segment, len(periods), "starts, both scenarios, all accounts checked", file=sys.stderr)


def payload(source):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(FIELDS)
    count = 0
    for row in lines(source):
        assert len(row) == len(FIELDS)
        writer.writerow(row)
        count += 1
    assert count == 14112
    return output.getvalue().encode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", type=Path, default=CACHE/"runs/test/primary.parquet")
    parser.add_argument("--new", type=Path, help="Save a new .csv.gz file. Refuses to overwrite.")
    opt = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Run without -O")
    raw = payload(opt.panel)
    if opt.new:
        with opt.new.open("xb") as file, gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as out:
            out.write(raw)
    else:
        if raw != gzip.decompress(TABLE.read_bytes()):
            raise ValueError("Different restart results")
    print("14,112 starts checked. Uncompressed SHA-256", hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
