"""Retrospective coverage audit, starting with news rather than trades.

Classify the *same* scheduled issuer-days at each step. A missing minute
archive cannot remove an event from the denominator. The future security
type, added last, is never available to a selection rule.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from earlier import announcements
from issuers import ORD, load_issuers
from ledger import CAL, WINDOWS
from midas import labels
from pools import FUNDS
from scoring import OUT, publish
from stock_rules import EARLY, MONTHS, history, levels, records, rolling_med

KEY = ["i", "symbol"]
RANKS = ["up_rank", "down_rank", "break_rank"]
CHECKS = ["turnover_known", "liquid", "ready", "any_record", "first15", "admitted"]
FLAGS = ["mapped", "identified", *CHECKS, "relative"]
STAGES = ["overnight", *FLAGS, "up", "down", "break", "up_order", "down_order", "break_order"]


def filing_days():
    t = announcements(CAL)
    t = t.loc[CAL.dates[t.i] >= "2015-01-01", ["i", "cik", "accession"]].copy()
    t["date"] = CAL.dates[t.i]
    src = load_issuers(WINDOWS["test"][1])
    t["symbol"], sic = src.identity.symbols_for(t.cik.to_numpy(), ORD[t.i])
    t["mapped"] = t.symbol.ne("")
    t["identified"] = t.mapped & (sic > 0)
    # An independent walk from all header timestamps must recover all
    # issuer-day keys used by the original filing universe.
    cols = ["i", "symbol", "cik", "accession"]
    a = t.loc[t.identified, cols]
    b = src.events.loc[src.events.kind.eq("results"), cols]
    assert len(a) == len(b) == len(a.merge(b, on=cols, how="inner", validate="1:1"))
    assert not a.duplicated(KEY).any() and not t.duplicated(["i", "cik"]).any()
    assert not a.symbol.isin(FUNDS).any()
    return t.sort_values(["i", "cik"]).reset_index(drop=True)


def classify(g):
    """Emit only flags and within-day ranks. Missing information never passes."""
    g["turnover_known"] = g.lag_dollars.notna()
    g["liquid"] = g.lag_dollars.ge(20e6)
    g["ready"] = g.liquid & g.lag_first.notna() & g.previous.notna()
    g["any_record"] = g.minutes.gt(0)
    g["first15"] = g.dv15.notna()
    g["admitted"] = g.liquid & g.c14.ge(10.) & g.dv15.ge(500000.) & g.cap15.ge(1.)
    g["rv"] = g.dv15/g.lag_first
    g["relative"] = g.admitted & g.rv.ge(2)
    gap = g.o0/g.previous-1
    advance = g.c14.gt(g.o0)
    for k, condition in zip(RANKS, (advance & gap.between(.02, .20),
                                    advance & gap.between(-.20, -.02),
                                    g.c4.gt(g.o0) & g.c14.gt(g.h5)), strict=True):
        choice = g[g.relative & condition].sort_values(
            ["i", "rv", "symbol"], ascending=[True, False, True])
        g[k] = 0
        g.loc[choice.index, k] = 1+choice.groupby("i").cumcount()
    return g


def examine(month, frame):
    t = frame.copy()
    names = pd.Index(sorted(t.symbol.unique()))
    data, past, days = history(month)
    a, b = np.searchsorted(days, t.i), names.get_indexer(t.symbol)
    assert (days[a] == t.i).all() and (b >= 0).all() and len(past)-len(days) == 20
    # Keep every historical filing key even if all of today's prices are missing.
    for source, field in [("dollars", "lag_dollars"), ("dv15", "lag_first")]:
        t[field] = rolling_med(levels(data, past, names, source))[a+20, b]
    t["previous"] = levels(data, past, names, "close")[a+19, b]
    assert (past[a+19] == t.i-1).all()
    g = t.merge(data[KEY+["minutes", "dv15"]], how="left", on=KEY, validate="1:1")
    g = g.merge(records(month, "opening")[KEY+EARLY], how="left", on=KEY, validate="1:1")
    return classify(g)[KEY+CHECKS+["relative", *RANKS]]


def pair_rates(group):
    """Standardize both groups to the matched mix of subsequently missing tickers."""
    active = group.later_kind.eq("stock")
    matched = group[group.cap_rank.gt(0)].copy()
    matched["later_stock"] = active.loc[matched.index]
    matched["month"] = matched.date.dt.to_period("M")
    cells = matched.groupby(["month", "cap_rank", "later_stock"])
    numbers = cells.size().unstack().reindex(columns=[False, True]).dropna()
    use = cells[CHECKS].mean()
    result = []
    for field in CHECKS:
        t = use[field].unstack().reindex(index=numbers.index, columns=[False, True])
        row = dict(field=field, cells=len(numbers))
        for flag, name in [(True, "retained"), (False, "missing")]:
            x = group.loc[active.eq(flag), field]
            row[name] = len(x)
            row[name+"_observed"] = x.sum()
            row[name+"_matched"] = int(numbers[flag].sum())
            row[name+"_pct"] = x.mean()*100
            row[name+"_matched_pct"] = (np.average(t[flag], weights=numbers[False])*100
                                        if len(numbers) else np.nan)
        result.append(row)
    return pd.DataFrame(result)


def summarize(t):
    x = t.assign(overnight=1)
    for field in RANKS:
        name = field.split("_")[0]
        x[name] = x[field].gt(0)
        x[name+"_order"] = x[field].between(1, 3)
    x["year"] = x.date.dt.year
    year = x.groupby(["window", "year"])[STAGES].sum().reset_index()
    panels = []
    for window, part in x[x.kind.eq("stock")].groupby("window"):
        for subset, selected in [("identified", part), ("ready", part[part.ready.eq(1)])]:
            panels.append(pair_rates(selected).assign(window=window, sample=subset))
    return year, pd.concat(panels, ignore_index=True)


def run(root=OUT):
    all_days = filing_days()
    selected = all_days[all_days.identified].copy()
    early = []
    for m, group in selected.groupby(selected.date.dt.strftime("%Y-%m")):
        early.append(examine(m, group))
        if m.endswith("-12"):
            print("Filing denominators", m, flush=True)
    assert len(early) == len(MONTHS)-1
    sampled = selected.merge(pd.concat(early), on=KEY, how="left", validate="1:1")
    assert not sampled.isna().any().any()
    # Only now attach ex-post types; no P&L or exit data enter this module.
    tagged = labels(sampled)
    t = all_days[~all_days.identified].copy()
    for col in CHECKS+["relative"]:
        t[col] = False
    for col in RANKS:
        t[col] = 0
    t["kind"], t["later_kind"], t["cap_rank"] = "unused", "unused", -1
    t = pd.concat([tagged, t], ignore_index=True).sort_values(["date", "cik"])
    assert len(t) == len(all_days)
    t["window"] = np.select([t.date.lt("2020-01-01"), t.date.lt("2023-01-01")],
                            ["develop", "validate"], default="test")
    t[FLAGS] = t[FLAGS].astype("int8")
    use = t[["window", "date", "cik", "accession", "symbol", *FLAGS, *RANKS,
             "kind", "later_kind", "cap_rank"]]
    year, gaps = summarize(use)
    publish(use, root/"test/release_reach.csv.gz")
    publish(year, root/"test/release_stages.csv")
    publish(gaps, root/"test/release_attrition.csv", precision="%.14g")
    print("Full overnight issuer-days", len(t), "with usable identities", len(selected))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(root=cli.parse_args().out)
