"""Reconcile scheduled membership changes with the historical component feed.

Only the two documented one-day discrepancies are corrected in the audit.
No price, coverage or return is used to pick the adjustment, and the base
accounts retain the component feed used in the original comparison.
"""
from pathlib import Path
import argparse
from dataclasses import replace

import numpy as np
import pandas as pd

from inputs import CACHE
from issuers import load_issuers
from ledger import CAL, WINDOWS
from notices import calendar_checks
from panels import read_panel
from scoring import OUT, publish
from stock_rules import opening_plans, prepare_month

FAMILIES = ["X.sp", "X.100", "X.ex"]
ISSUES = {("BHF", "2019-04-02"), ("FLR", "2019-06-03")}


def compare(members):
    index = calendar_checks()[0]
    rows = []
    for row in index.itertuples():
        expected = (row.side == "drop", row.side == "add")
        flow = members.at[pd.Timestamp(row.flow_date), row.symbol]
        after = members.at[pd.Timestamp(row.effective_open), row.symbol]
        same = expected == (flow, after)
        rows.append(dict(symbol=row.symbol, side=row.side, published=row.published,
                         source_row=row.source_row, flow_date=row.flow_date,
                         effective_open=row.effective_open, member_on_flow=flow, member_after=after,
                         agrees=same))
    info = pd.DataFrame(rows)
    bad = info[~info.agrees]
    assert set(zip(bad.symbol, bad.flow_date)) == ISSUES
    assert (bad.side.eq("drop") & ~bad.member_on_flow & ~bad.member_after).all()
    return info


def picks(items, day):
    return [p.symbol for p in items if p.day == day]


def run(root=OUT):
    old = load_issuers(WINDOWS["validate"][1])
    check = compare(old.members)
    m = old.members.copy()
    full = np.flatnonzero(CAL.full)
    affected = []
    for s, d in sorted(ISSUES):
        j = CAL.dates.get_loc(d)
        assert j in full and m.at[CAL.dates[j-1], s] and not m.at[CAL.dates[j], s]
        m.at[CAL.dates[j], s] = True
        affected.extend(full[np.searchsorted(full, j):][:21])
    assert len(set(affected)) == 42
    edited = replace(old, members=m)
    main = read_panel(CACHE/"runs"/"validate"/"primary.parquet")
    months = CAL.dates[affected].to_period("M")
    changes = []
    for month in sorted(set(months)):
        dates = np.array(affected)[months == month]
        primary, _ = opening_plans(prepare_month(str(month), old))
        revised, _ = opening_plans(prepare_month(str(month), edited))
        for name in FAMILIES:
            for day in dates:
                before = picks(primary[name], day)
                original = picks([o.plan for o in main[name]], day)
                assert before == original
                after = picks(revised[name], day)
                changes.append(dict(date=CAL.dates[day], rule=name, before="|".join(before),
                                  after="|".join(after), reordered=before != after,
                                  changed_names=set(before) != set(after)))
    changes = pd.DataFrame(changes).sort_values(["date", "rule"])
    assert len(changes) == len(FAMILIES)*42
    publish(check, root/"index_alignment.csv")
    publish(changes, root/"index_recheck.csv")
    print(len(check), "boundaries,", int(check.agrees.sum()), "agree,",
          int(changes.changed_names.sum()), "sets and", int(changes.reordered.sum()),
          "ordered lists changed across", len(changes), "account-days")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    run(**vars(cli.parse_args()))
