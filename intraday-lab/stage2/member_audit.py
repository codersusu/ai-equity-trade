"""Audit missing minute coverage in a changing index, never used for trading.

The terminal ticker and same-day SEC classification are deliberately future
labels. They only stratify coverage, not profitability. Observations outside
the matched strata remain in the raw denominator, including special tickers.
"""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from bars import MONTHS
from issuers import sp_members
from ledger import CAL, WINDOWS
from midas_io import read_quarter
from scoring import OUT, publish
from stock_rules import records

FIELDS = ["any_bar", "first", "early", "decision", "minute_300", "last"]
KEYS = ["i", "symbol"]


def summarize(grid, status, daily, opening):
    days = grid.merge(status, on=KEYS, how="left", validate="1:1")
    days = days.merge(daily, on=KEYS, how="left", validate="1:1")
    days = days.merge(opening, on=KEYS, how="left", validate="1:1")
    days["cap"] = days.cap_rank.fillna(-1).astype(int)
    days["simple"] = days.symbol.str.fullmatch(r"[A-Z]{1,5}")
    days["any_bar"] = days.minutes.notna()
    days["first"] = days.o0.notna()
    days["early"] = days.dv15.notna()
    days["decision"] = days.early & days.c14.notna()
    days["minute_300"] = days.minutes.ge(300)
    days["last"] = days.close.notna()
    assert (~days.early | days["first"]).all()
    measures = {"n": ("symbol", "size"), **{k: (k, "sum") for k in FIELDS}}
    result = days.groupby(["i", "simple", "term", "cap"]).agg(**measures).reset_index()
    result.insert(1, "date", CAL.dates[result.i])
    return result


def quarterly(period, members):
    labels = read_quarter(period)
    classes = labels[labels.stock & labels.cap_rank.gt(0)].copy()
    classes["i"] = CAL.dates.get_indexer(classes.date)
    dates = members.index
    assert dates.equals(CAL.dates)
    active = np.flatnonzero((dates.to_period("Q") == period) & CAL.full)
    i, j = np.nonzero(members.values[active])
    grid = pd.DataFrame(dict(i=active[i], symbol=members.columns[j],
                             term=members.loc["2026-03-31"].values[j]))
    months = dates[active].to_period("M").unique()
    def pull(kind, cols):
        return pd.concat([records(str(m), kind)[KEYS+cols] for m in months], ignore_index=True)
    daily = pull("daily", ["minutes", "dv15", "close"])
    opening = pull("opening", ["o0", "c14"])
    return summarize(grid, classes[KEYS+["cap_rank"]], daily, opening)


def compare(cells):
    """Standardize the terminal group to non-terminal weights on common support."""
    data = cells[cells.simple]
    a, b = [data[data.term.eq(x)] for x in (False, True)]
    keys = ["i", "cap"]
    pairs = a[a.cap.gt(0)].merge(b, on=keys, suffixes=("_a", "_b"), validate="1:1")
    n = pairs.n_a.sum()
    answer = []
    for field in FIELDS:
        answer.append(dict(field=field, former=a.n.sum(), terminal=b.n.sum(),
                          former_rate=a[field].sum()/a.n.sum() if len(a) else np.nan,
                          terminal_rate=b[field].sum()/b.n.sum() if len(b) else np.nan,
                          paired_former=n, paired_cells=len(pairs),
                          former_matched=pairs[field+"_a"].sum()/n if n else np.nan,
                          terminal_matched=((pairs[field+"_b"]/pairs.n_b)*pairs.n_a).sum()/n
                          if n else np.nan))
    return pd.DataFrame(answer)


def run(root, through="2026-03"):
    members = sp_members()
    quarters = pd.PeriodIndex(MONTHS[1:MONTHS.index(through)+1], freq="M").asfreq("Q").unique()
    result = pd.concat([quarterly(q, members) for q in quarters], ignore_index=True)
    assert result.date.max().strftime("%Y-%m") == through
    parts = []
    for w in ["develop", "validate", "test"]:
        keep = result[result.date.between(*WINDOWS[w])]
        if len(keep):
            parts.append(compare(keep).assign(window=w))
    for year, keep in result.groupby(result.date.dt.year):
        parts.append(compare(keep).assign(window=str(year)))
    summary = pd.concat(parts, ignore_index=True)
    publish(result, root/"test/member_cells.csv.gz")
    publish(summary, root/"test/member_coverage.csv")
    print(summary[summary.field.eq("early")].to_string(index=False))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
