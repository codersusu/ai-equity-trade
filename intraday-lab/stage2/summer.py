"""Replay the fixed post-primary five-minute rules on older file vintages.

One independent account per rule/scenario spanning 43 days across three
disjoint slices. No price, volume or trailing feature crosses file vintages.
Overlapping dates in adjacent vintages are used only for diagnostics.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from later import RULES, features, files, identities, overnight, select
import later_io
from market import sessions
from release_check import headers
from scoring import OUT, publish
import summer_io as src

USE = {7: ("2026-07-01", "2026-07-30"), 17: ("2026-07-31", "2026-08-12"),
       34: ("2026-08-13", "2026-08-31")}
CLOCK = sessions(USE[7][0], USE[34][1])
ID = ["date", "symbol"]
ORDER = ["rule", "date", "symbol", "quarter", "cik", "event"]
MARKS = "i symbol o20 o25 v20 v25 x385 v385 last".split()
FIELDS = "bars dollars dv15 o0 h5 c4 c14 cap15 close o20 v20 o25 v25 x385 v385 last".split()


def window(v):
    cal = src.clock(v) if v in USE else later_io.CAL
    valid = np.flatnonzero(cal.full)[20:]
    use = valid[cal.dates[valid].isin(CLOCK.dates)]
    assert len(use) and use[0] >= 20
    if v in USE:
        a, b = USE[v]
        required = CLOCK.dates[(CLOCK.dates >= a) & (CLOCK.dates <= b)]
        assert set(required).issubset(cal.dates[use])
    return cal, use


def replay(v, news):
    cal, stage = window(v)
    path = src.FOLDER/f"{v}.parquet" if v in USE else later_io.DEST/"intraday.parquet"
    data = pd.read_parquet(path)
    f = features(data, cal, stage)
    events = overnight(news, cal, stage[0])
    grid, stats = identities(stage, "2026q1", events, f, cal)
    chosen, frequencies = select(grid, days=cal.dates, stage=stage)
    audit = pd.DataFrame(stats).merge(frequencies, on="date", validate="1:1").assign(version=v)
    assert len(audit) == len(stage) and audit.date.is_unique
    # Freeze all ranks before attaching any execution marks.
    marks = data.rename(columns={"day": "i"})[MARKS]
    fixed = chosen.merge(marks, on=["i", "symbol"], how="left", validate="m:1").assign(version=v)
    assert not fixed.duplicated(["rule", *ID]).any()
    bars = data.assign(date=cal.dates[data.day])
    bars = bars[bars.date.le(CLOCK.dates[-1])].set_index(ID)[FIELDS]
    print(v, "after warmup", len(audit), "days", len(fixed), "orders", flush=True)
    return bars, audit, fixed


def compare(v, w, earlier, latest):
    x, y = earlier[0], latest[0]
    info = dict(old=v, new=w)
    overlap = x.index.get_level_values("date").unique().intersection(y.index.get_level_values("date"))
    a, b = (s.loc[s.index.get_level_values("date").isin(overlap)] for s in (x, y))
    both = a.index.intersection(b.index)
    m, n = a.loc[both], b.loc[both]
    common = dict(**info, days=len(overlap), older=len(a), newer=len(b), common=len(both),
                  older_only=len(a)-len(both), newer_only=len(b)-len(both))
    metrics = []
    for field in FIELDS:
        # Count daily sums and bar counts only on observed days. A true
        # zero participation cap (valid volume < 100) remains observable.
        p, q = m[field], n[field]
        if field in ("dollars", "bars"):
            p, q = p.where(m.bars.gt(0)), q.where(n.bars.gt(0))
        joint = p.notna() & q.notna()
        # A change from zero is always material. Use symmetric relative
        # scale so that zero/zero is an exact match.
        scale = np.maximum(p.abs(), q.abs())
        metrics.append(dict(**common, field=field, both=int(joint.sum()),
                       left_lost=int((p.notna() & q.isna()).sum()),
                       right_gain=int((p.isna() & q.notna()).sum()),
                       same=int((joint & p.eq(q)).sum()),
                       above_bp=int((joint & (p-q).abs().gt(scale*1e-4)).sum())))
    days = pd.Index(earlier[1].date).intersection(latest[1].date)
    assert len(days) > 0
    orders = []
    for rule in RULES:
        def view(records):
            t = records[2]
            return t[t.rule.eq(rule) & t.date.isin(days)].set_index(ID)
        before, after = view(earlier), view(latest)
        same = before.index.intersection(after.index)
        l, r = before.loc[same], after.loc[same]
        assert l.event.equals(r.event) and l.cik.equals(r.cik)
        def changed(fields):
            a, b = l[fields], r[fields]
            valid = a.eq(b) | (a.isna() & b.isna())
            return int((~valid).any(axis=1).sum())
        orders.append(dict(**info, rule=rule, days=len(days), first=days.min(), last=days.max(),
                  older=len(before), newer=len(after), common=len(same),
                  older_only=len(before)-len(same), newer_only=len(after)-len(same),
                  size_input_change=changed(["c14", "cap15"]),
                  base_price_change=changed(["o20", "x385"]),
                  volume_change=changed(["v20", "v385"])))
    return metrics, orders


def run(root=OUT):
    src.prepare()
    later_io.prepare()
    assert len(CLOCK.dates) == 43 and CLOCK.full.all()
    out = root/"test"
    news = headers()
    stats, orders, quality, changes, decision = [], [], [], [], []
    previous = None
    for v in [*USE, 89]:
        current = replay(v, news)
        if previous is not None:
            rows, summary = compare(prior, v, previous, current)
            changes.extend(rows)
            decision.extend(summary)
        previous, prior = current, v
        if v in USE:
            quality.append(pd.read_csv(src.FOLDER/f"{v}_quality.csv"))
            for key, target in [(1, stats), (2, orders)]:
                t = current[key]
                target.append(t[t.date.between(*USE[v])])
    coverage = pd.concat(stats, ignore_index=True)
    chosen = pd.concat(orders, ignore_index=True)
    assert pd.DatetimeIndex(coverage.date).equals(CLOCK.dates)
    assert not chosen.duplicated(["rule", *ID]).any()
    publish(coverage, out/"summer_coverage.csv")
    publish(chosen[ORDER+["version"]], out/"summer_orders.csv")
    publish(pd.concat(quality, ignore_index=True), out/"summer_quality.csv")
    publish(pd.DataFrame(changes), out/"vintage_fields.csv")
    publish(pd.DataFrame(decision), out/"vintage_orders.csv")
    files(chosen, out, "summer", CLOCK.dates)
    print("Summer period", len(coverage), "full sessions,", len(chosen), "plans", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    run(**vars(cli.parse_args()))
