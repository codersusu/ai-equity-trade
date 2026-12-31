"""First tape prints, quoted touch and five-minute labels, two sample days.

Positive difference means paying more on entry or receiving less on exit
when crossing the snapshot instead of marking at the first qualifying print.
This is not a signed trade test, a trading strategy or a fill probability.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from nbbo_check import CLOCK, CLOCKS, DELAYS, FOLDER, INDEX, TIER, build_grid, groups
from nbbo_events import FLAGS, states
from scoring import OUT, publish
from summer import window
import summer_io
from taq_io import DAYS, convert, panel, symbols

TYPES = ["regular", "ex_I"]
BREAKS = ["universe", "clock", "cohort", "allocation"]
KEY = INDEX+["hhmm"]


def cohorts(root, tags):
    days = list(DAYS)
    for clock, category, allocation, names, dollars in groups(root):
        level = "stock" if clock == "X" or category == "march_extra" else category
        t = pd.MultiIndex.from_product([days, names], names=INDEX).to_frame(index=False)
        yield ("fixed", clock, category, allocation), t.assign(dollars=dollars, plan=np.nan), level
    for status in ("original", "thin"):
        t = tags[tags.pool.eq(status)]
        for signal in FLAGS:
            sub = t.loc[t[signal], INDEX+["plan"]].copy()
            yield (status, "X", signal, "plan"), sub.assign(dollars=9000.), "stock"


def quotes(names):
    frames, raw, corrected = [], [], []
    for day in DAYS:
        data = pd.read_parquet(FOLDER/f"{day}.parquet")
        normalized = convert(day, data)
        meta = symbols(day)
        previous = set(data.symbol)
        after = set(normalized.symbol)
        raw.append(pd.DataFrame({"symbol": sorted(previous), "day": day}))
        corrected.append(pd.DataFrame({"symbol": sorted(after), "day": day}))
        assert set(normalized.symbol).issubset(meta.sip)
        obs = build_grid(normalized, names, day)
        obs = obs.loc[obs.slot.mod(len(DELAYS)).eq(0)].copy()
        obs["hhmm"] = np.array(CLOCKS)[obs.slot.to_numpy()//len(DELAYS)]
        frames.append(obs)
    return (pd.concat(frames, ignore_index=True).set_index(KEY, verify_integrity=True),
            pd.MultiIndex.from_frame(pd.concat(raw, ignore_index=True)[INDEX]),
            pd.MultiIndex.from_frame(pd.concat(corrected, ignore_index=True)[INDEX]))


def prints():
    out = []
    for day in DAYS:
        x = convert(day, panel(day, "TRADE"))
        out.append(x.assign(day=day))
    prices = pd.concat(out, ignore_index=True).set_index(KEY+["sample"], verify_integrity=True)
    return {name: prices.xs(name, level="sample") for name in TYPES}


def mapping(choices, old, new):
    seen = pd.MultiIndex.from_frame(choices[INDEX])
    before, after = seen.isin(old), seen.isin(new)
    return dict(pairs=len(seen), direct=int(before.sum()), sip=int(after.sum()),
                recovered=int((~before & after).sum()), lost=int((before & ~after).sum()))


def mark(universe, clock, t, tier, grid, tape):
    def lookup(source, minute):
        k = pd.MultiIndex.from_frame(t[INDEX].assign(hhmm=minute))
        return source.reindex(k).reset_index(drop=True)
    a, b = CLOCK[clock]
    entry, exit_ = lookup(grid, a), lookup(grid, b)
    start, stop = lookup(tape, a), lookup(tape, b)
    amount = (np.floor(t.dollars.to_numpy()/entry.mid) if universe == "fixed"
              else pd.Series(t.plan.to_numpy()))
    valid = entry.mid.notna() & exit_.mid.notna() & amount.ge(1)
    prints_ok = start.price.gt(0) & stop.price.gt(0)
    sufficient = entry.az.ge(amount) & exit_.bs.ge(amount)
    within = start.wait_s.lt(1.) & stop.wait_s.lt(1.)
    nominal = 1e4*((entry.ask/entry.mid-1)+(1-exit_.bid/exit_.mid))
    diff_in = (entry.ask/start.price-1)*1e4
    diff_out = (1-exit_.bid/stop.price)*1e4
    delta = (diff_in+diff_out).where(valid & prints_ok)
    return pd.DataFrame(dict(day=t.day.to_numpy(), valid=valid, paired=prints_ok, sized=valid & sufficient,
                      observed=valid & prints_ok, fast=valid & prints_ok & within, entry=diff_in,
                      exit=diff_out, delta=delta, quoted=nominal, wait_in=start.wait_s, wait_out=stop.wait_s,
                      odd=start.odd.eq(True) | stop.odd.eq(True),
                      above=delta.gt(sum(tier[:2])*2), stress=delta.gt(sum(tier[2:])*2)))


def ordered(series, qs):
    if len(series) == 0:
        return [np.nan]*len(qs)
    return np.quantile(series.to_numpy(), qs)


def summary(t, first_second):
    chosen = t[t.fast if first_second else t.observed]
    pct = ordered(chosen.delta, [.1, .5, .9])
    medians = {c+"_p50": ordered(chosen[c], [.5])[0] for c in ["wait_in", "wait_out", "entry", "exit", "quoted"]}
    return dict(pairs=len(t), quotes=t.valid.sum(), visible=t.sized.sum(), two_trades=t.paired.sum(),
        matched=len(chosen), enough=chosen.sized.sum(), touches_odd=chosen.odd.sum(),
        negative=chosen.delta.lt(0.).sum(), above_base=chosen.above.sum(), above_stress=chosen.stress.sum(),
        delta_p10=pct[0], delta_p50=pct[1], delta_p90=pct[2], **medians)


def bar_checks(tags, tapes):
    d = pd.read_parquet(summer_io.FOLDER/"7.parquet")
    cal, ids = window(7)
    d = d[d.day.isin(ids[:2])].copy()
    d["day"] = cal.dates[d.day].strftime("%Y%m%d")
    d = d.set_index(INDEX, verify_integrity=True)
    result = []
    for pool in ["original", "thin"]:
        for signal in FLAGS:
            tag = tags[tags.pool.eq(pool) & tags[signal]]
            names = pd.MultiIndex.from_frame(tag[INDEX])
            for hhmm, field in [(950, "o20"), (1555, "x385")]:
                ref = d.reindex(names)[field].reset_index(drop=True)
                for sample, tape in tapes.items():
                    raw = tape.reindex(pd.MultiIndex.from_frame(tag[INDEX].assign(hhmm=hhmm))).reset_index(drop=True)
                    v = pd.DataFrame(dict(day=tag.day.to_numpy(), ref=ref, price=raw.price, wait=raw.wait_s))
                    for day in [*DAYS, "both"]:
                        part = v if day == "both" else v[v.day.eq(day)]
                        common = part.dropna()
                        spread = (common.ref/common.price-1).abs()*1e4
                        percentiles = ordered(spread, [.5, .9])
                        result.append(dict(pool=pool, signal=signal, hhmm=hhmm, sample=sample, when=day,
                            pairs=len(part), bars=part.ref.notna().sum(), prints=part.price.notna().sum(),
                            matched=len(common), under_1s=common.wait.lt(1).sum(),
                            above_bp=spread.gt(1.).sum(), above_10bp=spread.gt(10.).sum(),
                            median_abs_bp=percentiles[0], p90_abs_bp=percentiles[1]))
    return pd.DataFrame(result)


def run(root=OUT):
    tags = states()
    tests = list(cohorts(root, tags))
    names = sorted({s for _, table, _ in tests for s in table.symbol})
    grid, old, new = quotes(names)
    data = prints()
    detail, changes = [], []
    for key, selected, level in tests:
        labels = dict(zip(BREAKS, key, strict=True))
        for day in DAYS:
            t = selected[selected.day.eq(day)]
            changes.append(dict(**labels, day=day, **mapping(t, old, new)))
        tier = TIER[level]
        for kind, tape in data.items():
            obs = mark(key[0], key[1], selected, tier, grid, tape)
            for day in [*DAYS, "both"]:
                part = obs if day == "both" else obs[obs.day.eq(day)]
                for fast in [False, True]:
                    detail.append(dict(**labels, sample=kind, when=day, first_second=int(fast),
                                       **summary(part, fast)))
    publish(pd.DataFrame(changes), root/"test/taq_aliases.csv")
    publish(pd.DataFrame(detail), root/"test/taq_quote_trades.csv")
    publish(bar_checks(tags, data), root/"test/taq_marks.csv")
    print("Print reference checked for", len(names), "symbols and", len(tests), "groups")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
