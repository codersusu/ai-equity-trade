"""Does the opening measurement alter the same day's eligibility and ranks?

Replace only the first three five-minute observations. Keep the 20-day
reference, prior close, identity, turnover screen, filings and rank rule fixed.
This mixes two feeds by design and never produces trading returns.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import later
from morning_io import DAYS, LABELS, confirmed, files
from release_check import headers
from scoring import OUT, publish
from stock_rules import choose
import summer
from taq_io import convert

KEY = ["i", "symbol"]
OBSERVED = ["o0", "h5", "c4", "c14", "dv15", "cap15"]
INDEX = ["date", "symbol"]


def sip_features(t):
    """Use exactly three bins. An absent third bin cannot imply a zero cap."""
    assert not t.duplicated(["symbol", "part"]).any()
    assert t.part.isin([0, 1, 2]).all()
    def grid(name):
        return t.pivot(index="symbol", columns="part", values=name).reindex(columns=[0, 1, 2])
    volume, price = grid("volume"), grid("last")
    value = (price*volume).sum(axis=1, min_count=3)
    df = pd.DataFrame(dict(o0=grid("first")[0], h5=grid("high")[0], c4=price[0],
                           c14=price[2], dv15=value, cap15=np.floor(volume[2]*.01)))
    assert df.index.is_unique
    return df


def observed():
    cal, ids = summer.window(7)
    ids = ids[:2]
    assert cal.dates[ids].strftime("%Y%m%d").tolist() == list(DAYS)
    raw = pd.read_parquet(summer.src.FOLDER/"7.parquet")
    primary = later.features(raw, cal, ids)
    events = later.overnight(headers(), cal, ids[0])
    known, _ = later.identities(ids, "2026q1", events, primary, cal)
    prior = []
    for i in ids:
        history = np.flatnonzero(cal.full[:i])[-20:]
        assert len(history) == 20 and history[-1] == i-1
        data = raw[raw.day.isin(history)]
        assert not data.duplicated(["symbol", "day"]).any()
        x = data.groupby("symbol", sort=False).dv15.agg(["count", "median"])
        x["reference"] = x["median"].where(x["count"].ge(16))
        x["previous"] = data.loc[data.day.eq(i-1)].set_index("symbol").close
        prior.append(x[["reference", "previous"]].assign(i=i).reset_index())
    panel = known.merge(pd.concat(prior, ignore_index=True), on=KEY, how="left", validate="1:1")
    bars = raw.loc[raw.day.isin(ids)].rename(columns={"day": "i"})[KEY+OBSERVED]
    numeric = bars.set_index(KEY).reindex(pd.MultiIndex.from_frame(panel[KEY])).reset_index(drop=True)
    tape = replace(panel, numeric)
    for k in ("rv", "early", "gap", "dv15", "cap15", "c14"):
        np.testing.assert_allclose(tape[k], panel[k], rtol=1e-13, atol=1e-13, equal_nan=True)
    for k in ("ready", "sec", "breakout"):
        assert tape[k].equals(panel[k])
    tape["date"] = cal.dates[tape.i]
    return tape, cal, ids


def replace(g, opening):
    assert opening.index.equals(g.index)
    t = g.copy()
    t[OBSERVED] = opening[OBSERVED]
    full = t.dv15.notna()
    t["early"] = t.c14/t.o0-1
    t["gap"] = t.o0/t.previous-1
    t["breakout"] = t.c4.gt(t.o0) & t.c14.gt(t.h5)
    t["rv"] = t.dv15/t.reference
    t["ready"] = t.c14.ge(10.) & t.cap15.ge(1.) & full
    t["sec"] = t.ready & t.large & t.dv15.ge(500000.)
    return t


def replay(t):
    volume = t.rv.ge(2)
    shock = t.sec & volume
    announce = shock & t.accession.notna()
    trend = announce & t.early.gt(0)
    marks = {"eligible": t.sec, "shock": shock,
             "X.65": t.ready & t.symbol.isin(later.OLD) & volume & t.breakout,
             "X.sec": shock & t.breakout, "N.break": announce & t.breakout,
             "N.up": trend & t.gap.between(.02, .20),
             "N.down": trend & t.gap.between(-.20, -.02)}
    names = {}
    for rule, mask in marks.items():
        names[rule, "candidate"] = mask
        if rule in later.RULES:
            ranks = choose(t, mask, t.rv)
            names[rule, "order"] = pd.Series(t.index.isin(ranks.index), index=t.index)
    return names


def check_original(g, root):
    directory = root/"test"
    dates = g.date.dt.strftime("%Y-%m-%d")
    staged = pd.read_csv(directory/"summer_orders.csv", keep_default_na=False)
    staged = staged[staged.date.isin(dates)]
    stats = pd.read_csv(directory/"summer_coverage.csv").set_index("date")
    quotes = pd.read_csv(directory/"nbbo_events.csv", dtype={"when": str})
    base = quotes.loc[quotes.pool.eq("original") & quotes.seconds.eq(0)].set_index(["when", "signal"])
    names = replay(g)
    for dt in dates.unique():
        for (label, kind), mask in names.items():
            today = set(g.loc[dates.eq(dt) & mask, "symbol"])
            if kind == "order":
                assert today == set(staged[(staged.rule == label) & (staged.date == dt)].symbol)
            elif label in later.RULES:
                assert len(today) == stats.at[dt, label]
            else:
                assert len(today) == base.at[(dt.replace("-", ""), label), "pairs"]
    return names


def summaries(primary, new):
    assert primary[INDEX].equals(new[INDEX])
    one = primary.dv15.notna()
    two = new.dv15.notna()
    both = one & two
    p, q = primary[both], new[both]
    proportion = p.dv15/q.dv15
    a = (p.o0/q.o0-1).abs()*1e4
    b = (p.c14/q.c14-1).abs()*1e4
    pos = lambda t: t.c14.gt(t.o0)
    size = lambda t: np.minimum(np.floor(9000./t.c14), t.cap15)
    return dict(pairs=len(primary), vendor=one.sum(), tape=two.sum(), matched=both.sum(),
        value_ratio_p10=proportion.quantile(.1), value_ratio_p50=proportion.median(),
        value_ratio_p90=proportion.quantile(.9), within_5pct=(proportion-1).abs().le(.05).sum(),
        within_20pct=(proportion-1).abs().le(.20).sum(),
        open_abs_p50_bp=a.median(), open_abs_p90_bp=a.quantile(.9), open_above_bp=a.gt(1.).sum(),
        close_abs_p50_bp=b.median(), close_abs_p90_bp=b.quantile(.9), close_above_bp=b.gt(1.).sum(),
        early_different=pos(p).ne(pos(q)).sum(), break_different=p.breakout.ne(q.breakout).sum(),
        cap_different=p.cap15.ne(q.cap15).sum(), plan_different=size(p).ne(size(q)).sum())


def intersections(p, q):
    assert p.index.equals(q.index)
    either = (p | q).sum()
    shared = (p & q).sum()
    return dict(vendor=p.sum(), tape=q.sum(), both=shared, either=either,
                lost=(p & ~q).sum(), added=(~p & q).sum(),
                jaccard=shared/either if either else np.nan)


def compare(control, frames, ids, before):
    stats, memberships = [], []
    for variant, data in frames.items():
        assert data[INDEX].equals(control[INDEX])
        other = replay(data)
        for day in [*DAYS, "both"]:
            dates = control.date.dt.strftime("%Y%m%d")
            live = dates.eq(day) if day != "both" else control.i.isin(ids)
            for tag, pool in [("X.65", control.symbol.isin(later.OLD)), ("history", control.large)]:
                keep = pool & live
                results = summaries(control[keep], data[keep])
                stats.append(dict(day=day, variant=variant, cohort=tag, **results))
            for (name, stage), ref in before.items():
                results = intersections(ref[live], other[name, stage][live])
                memberships.append(dict(day=day, variant=variant, rule=name, stage=stage, **results))
    return pd.DataFrame(stats), pd.DataFrame(memberships)


def run(root=OUT):
    original, _, ids = observed()
    ref = check_original(original, root)
    print("Opening signals and orders from the five-minute source verified", flush=True)
    frames = {name: [] for name in LABELS}
    for day, i in zip(DAYS, ids, strict=True):
        confirmed(day)
        fresh = convert(day, pd.read_parquet(files(day)[0]))
        day_frame = original[original.i == i]
        for name in LABELS:
            table = sip_features(fresh.loc[fresh.variant.eq(name)])
            merged = table.reindex(day_frame.symbol)
            merged.index = day_frame.index
            frames[name].append(replace(day_frame, merged))
    joint = {v: pd.concat(x).sort_index() for v, x in frames.items()}
    fields, sets = compare(original, joint, ids, ref)
    publish(fields, root/"test/morning_bars.csv", precision="%.14g")
    publish(sets, root/"test/morning_ranks.csv", precision="%.14g")
    print("Checked first 15 minutes under", len(joint), "SIP filters", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    run(**vars(cli.parse_args()))
