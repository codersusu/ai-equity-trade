"""Changing minutes without changing the later signal or the share count.

Match only fixed-share fills of the two five-minute diagnostic books. A
short-sale report is not a quote and these sums do not form account returns.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from holdout_tape import month
from ledger import PrintPair, costs
from scoring import OUT, publish
import season_io as source
import venue_data as tape

TRIP = ["window", "rule", "date", "symbol"]
ESTIMATES = ["first", "last", "stress"]


def mark(qty, a, b):
    match = a is not None and b is not None
    d = dict(entry_lag=a.wait if a is not None else np.nan, exit_lag=b.wait if b is not None else np.nan,
             enough12=int(match and min(a.volume12, b.volume12) >= qty),
             enough60=int(match and min(a.volume, b.volume) >= qty))
    for k in ESTIMATES:
        d[k+"_usd"] = np.nan
        if match:
            first, final = (a.last, b.last) if k == "last" else (a.first, b.first)
            prices = PrintPair(first, a.volume, final, b.volume, 385)
            debit, credit, _ = costs(qty, prices, "stress" if k == "stress" else "base", "stock")
            d[k+"_usd"] = credit-debit
    return d


def cross(data, lookup, ref):
    fixed = data[data.rule.eq("X.65")]
    checked = 0
    for x in fixed.itertuples():
        for i in (16, 385):
            k = (x.date, x.symbol, i)
            a, b = lookup.get(k), ref.get(k)
            assert (a is None) == (b is None)
            if a is not None:
                assert a == b
            checked += 1
    return checked


def compare(t, data):
    rows = []
    for x in t.itertuples():
        key = (x.date, x.symbol)
        exit_ = data.get((*key, 385))
        for minutes in (16, 20, 25):
            d = mark(x.qty, data.get((*key, minutes)), exit_)
            rows.append(dict(window=x.window, rule=x.rule, date=x.date, symbol=x.symbol, qty=x.qty,
                         original_usd=x.pnl, clock=minutes, **d))
    df = pd.DataFrame(rows)
    df["complete"] = df.groupby(TRIP).first_usd.transform("count").eq(3).astype(int)
    return df


def report(rows):
    summaries = []
    for (period, name, clock), part in rows.groupby(["window", "rule", "clock"]):
        sets = {"full": part}
        if period == "summer":
            week = part.date.between("2026-08-03", "2026-08-07")
            sets.update(first_week=part[week], remainder=part[~week])
        for group, t in sets.items():
            for tag, matched in [("single_clock", t.first_usd.notna()), ("all_clocks", t.complete.eq(1))]:
                valid = t[matched]
                alternate = {k+"_usd": valid[k+"_usd"].sum(min_count=1) for k in ESTIMATES}
                summaries.append(dict(window=period, rule=name, clock=clock, subset=group, match=tag,
                     orders=len(t), paired=len(valid), original_usd=t.original_usd.sum(),
                     paired_usd=valid.original_usd.sum(), excluded_usd=t.loc[~matched, "original_usd"].sum(),
                     enough12=valid.enough12.sum(), enough60=valid.enough60.sum(),
                     entry_p50=valid.entry_lag.median(), exit_p50=valid.exit_lag.median(), **alternate))
    return pd.DataFrame(summaries)


def run(root=OUT):
    files, other = pd.read_csv(source.PIN), pd.read_csv(tape.PIN)
    orders = source.orders(root)
    rows, audited = [], 0
    for m in source.MONTHS:
        frame = orders[orders.month.eq(m)]
        _, data = month(files[files.month.eq(m)], source.FOLDER, m)
        _, original = month(other[other.month.eq(m)], tape.FOLDER, m)
        audited += cross(frame, data, original)
        rows.append(compare(frame, data))
    combined = pd.concat(rows, ignore_index=True)
    assert len(combined) == len(orders)*3
    assert audited == orders.rule.eq("X.65").sum()*2
    publish(combined, root/"test/season_triplets.csv.gz", precision="%.14g")
    publish(report(combined), root/"test/season_comparison.csv", precision="%.14g")
    print("Fixed fills", len(orders), "clock matches", audited, "individually cross-checked")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    run(**vars(cli.parse_args()))
