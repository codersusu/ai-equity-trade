"""Conditional execution diagnostics on two complete TAQ sample days.

Use the June/July historical 5-minute file to label morning states. Delayed
price changes are relative to the original SIP midpoint. These are execution
checks on main clocks, never a new simulated portfolio or a fill probability.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from later import features, identities, overnight
from nbbo_check import INDEX, build_grid, pair, summary
from nbbo_io import DAYS, DELAYS, FOLDER
from release_check import headers
from scoring import OUT, publish
from stock_rules import choose
from summer import window
import summer_io as src
from taq_io import convert

FLAGS = ["eligible", "filing", "shock", "N.up", "N.down", "N.break", "X.sec", "X.top3"]


def states():
    cal, stage = window(7)
    ids = stage[:2]
    assert cal.dates[ids].strftime("%Y%m%d").tolist() == list(DAYS)
    tape = pd.read_parquet(src.FOLDER/"7.parquet")
    panel = features(tape, cal, ids)
    events = overnight(headers(), cal, ids[0])
    g, _ = identities(ids, "2026q1", events, panel, cal)
    ok = g.issuer_ok & g.liquidity.notna() & g.ready & g.dv15.ge(500000.)
    g = g[ok].copy()
    g["pool"] = np.where(g.liquidity.ge(20e6), "original", "thin")
    g["day"] = cal.dates[g.i].strftime("%Y%m%d")
    g["eligible"] = True
    g["filing"] = g.accession.notna()
    g["shock"] = g.rv.ge(2)
    trend = g.filing & g.shock & g.early.gt(0)
    g["N.up"] = trend & g.gap.between(.02, .20)
    g["N.down"] = trend & g.gap.between(-.20, -.02)
    g["N.break"] = g.filing & g.shock & g.breakout
    g["X.sec"] = g.shock & g.breakout
    g["X.top3"] = False
    for _, group in g.groupby("pool"):
        chosen = choose(group, group["X.sec"], group.rv)
        g.loc[chosen.index, "X.top3"] = True
    g["plan"] = np.minimum(np.floor(9000./g.c14), g.cap15).astype("int64")
    assert not g.duplicated(INDEX).any() and g.plan.ge(0).all()
    return g[INDEX+["pool", "plan"]+FLAGS]


def snapshots(tags, day):
    data = convert(day, pd.read_parquet(FOLDER/f"{day}.parquet"))
    one = tags[tags.day.eq(day)].set_index(INDEX).sort_index()
    names = one.index.get_level_values("symbol")
    grid = build_grid(data, names, day)
    rows = []
    for seconds in DELAYS:
        price = pair(grid, "X", names, 8., seconds, 9000., 20., planned=one.plan)
        fields = price.set_index(INDEX).rename(columns={"eligible": "quoted"})
        joined = one.join(fields, validate="1:1")
        assert joined.quoted.notna().all()
        rows.append(joined.reset_index().assign(seconds=seconds))
    return pd.concat(rows, ignore_index=True)


def aggregate(t):
    totals = []
    for when in [*DAYS, "both"]:
        sample = t if when == "both" else t[t.day.eq(when)]
        for pool in ["original", "thin"]:
            for seconds in DELAYS:
                active = sample[sample.pool.eq(pool) & sample.seconds.eq(seconds)]
                for flag in FLAGS:
                    rows = active[active[flag]].drop(columns="eligible").rename(columns={"quoted": "eligible"})
                    stats = summary(rows)
                    stats["quoted"] = stats.pop("eligible")
                    totals.append(dict(when=when, pool=pool, seconds=seconds, signal=flag, **stats,
                                   planned=rows.plan.gt(0).sum(),
                                   within_base=(rows.both_ok & ~rows.above_base).sum(),
                                   within_stress=(rows.both_ok & ~rows.above_stress).sum()))
    return pd.DataFrame(totals)


def run(root=OUT):
    src.prepare()
    tags = states()
    samples = pd.concat([snapshots(tags, day) for day in DAYS], ignore_index=True)
    table = aggregate(samples)
    publish(table, root/"test/nbbo_events.csv")
    print(len(tags), "morning states,", len(samples), "clock pairs,", len(table), "summaries")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
