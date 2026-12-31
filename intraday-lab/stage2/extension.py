"""Independent clock outcomes on ETF prices, distinct from account returns.

Use non-overlapping time regions, alternative signal sources and two types
of marks. Report missing observations explicitly. No account is created.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from extension_data import DEST, FIRST, FULL, MONTHS, STOP, hours
from inputs import CACHE, PARENT
from ledger import ETF_CLASS
from panels import read_panel
from pools import EQUITY, GROUPS
from scoring import OUT, publish
from cycle import turn
from market import valid_ohlc

FROZEN = pd.Timestamp("2026-03-31")
SPLITS = {"overlap": FULL[FULL <= FROZEN], "extension": FULL[FULL > FROZEN]}
UNIVERSE = sorted(EQUITY)
CORE = GROUPS["core"]
BUCKETS = {3: CORE, 12: CORE+GROUPS["sector"],
           30: CORE+GROUPS["sector"]+GROUPS["style"]+GROUPS["industry"], 39: EQUITY}
ENDPOINTS = {"B": (61, 386, 11, 15), "M": (5, 385, 10, 15),
             "F": (5, 260, 10, 13), "H": (286, 385, None, None)}


def tables():
    by_hour, missing = [], []
    for s in UNIVERSE:
        frame, _ = hours(s)
        good = valid_ohlc(frame, require_volume=False)
        missing.extend((s, d.normalize(), d.hour) for d in frame.index[~good])
        frame = frame.loc[good].copy()
        frame["hour"] = frame.index.hour
        frame["date"] = frame.index.normalize()
        by_hour.append(frame.assign(symbol=s))
    h = pd.concat(by_hour, ignore_index=True)
    tape = pd.concat([pd.read_parquet(DEST/f"{m}.parquet") for m in MONTHS], ignore_index=True)
    tape = tape.set_index(["date", "symbol", "minute"], verify_integrity=True)
    h = h.set_index(["date", "symbol", "hour"], verify_integrity=True)
    return h, tape, pd.DataFrame(missing, columns=["symbol", "date", "hour"])


def panel(x, mark, field):
    return x[field].xs(mark, level=-1).unstack("symbol").reindex(index=FULL, columns=UNIVERSE)


def breadth(moves, selected):
    known = moves[CORE].notna().all(axis=1)
    up = moves[CORE].gt(0).all(axis=1)
    choices = {}
    for size, names in BUCKETS.items():
        subset = moves.loc[up, sorted(names)]
        choices[f"B.{size}"] = subset.idxmax(axis=1).to_dict()
    mask = up & moves[selected].notna()
    choices["B.fit"] = {d: selected for d in FULL[mask]}
    return choices, known


def infer_signals(hourly, tape, nominees):
    h = panel(hourly, 9, "close")/panel(hourly, 9, "open")-1
    t = panel(tape, 59, "last")/panel(tape, 0, "last")-1
    decision, good_h = breadth(h, nominees["B.fit"])
    compare, good_t = breadth(t, nominees["B.fit"])
    fed = FULL.isin(pd.read_csv(PARENT/"fomc.csv", parse_dates=["date"]).date)
    impulse = panel(tape, 284, "last")[CORE]/panel(tape, 269, "last")[CORE]-1
    gate = fed & impulse.gt(0.).all(axis=1)
    decision["H.fed"] = {day: "QQQ" for day in FULL[gate]}
    h_ok = {key: good_h for key in compare}
    t_ok = {key: good_t for key in compare}
    t_ok["H.fed"] = impulse.notna().all(axis=1)
    h_ok["H.fed"] = pd.Series(fed, index=FULL)
    for k in compare:
        if k != "B.fit":
            n = int(k.split(".")[1])
            h_ok[k] = h[BUCKETS[n]].notna().all(axis=1)
            t_ok[k] = t[BUCKETS[n]].notna().all(axis=1)
        else:
            h_ok[k] = h_ok[k] & h[nominees[k]].notna()
            t_ok[k] = t_ok[k] & t[nominees[k]].notna()
    return decision, compare, h_ok, t_ok, fed


def pairs(choices, left, dates):
    test = {(d, s) for d, s in choices.items() if d in dates}
    ref = {(d, s) for d, s in left.items() if d in dates}
    a, b = [{d for d, s in pool} for pool in (test, ref)]
    return dict(signals=len(test), ref_signals=len(ref), same_days=len(a & b),
                same_picks=len(test & ref), union=len(test | ref),
                same_pct=100*len(test & ref)/len(test | ref) if test or ref else np.nan)


def compare_sources(main, decision, compare, h_ok, t_ok):
    out = []
    for region, dates in SPLITS.items():
        for key, picks in decision.items():
            first = h_ok[key].reindex(dates)
            other = t_ok[key].reindex(dates)
            use = first & other
            if key == "H.fed":
                complete = dates[use]
                relevant = int(first.sum())
            else:
                complete = dates[use]
                relevant = len(dates)
            data = dict(period=region, rule=key, sessions=relevant, complete=len(complete))
            def report(marker, src):
                for label, days in [("all", dates), ("complete_hour_and_trf", complete)]:
                    out.append(dict(**data, reference=marker, sample=label, **pairs(picks, src, days)))
            if key in compare:
                report("trf_signal", compare[key])
            if region == "overlap":
                from ledger import CAL
                orders = {CAL.dates[o.plan.day]: o.plan.symbol for o in main[key]}
                report("minute_signal", orders)
    return pd.DataFrame(out)


def intents(decision, nominees, fed):
    rows = []
    for key, mapping in decision.items():
        for day, symbol in mapping.items():
            rows.append((key, day, symbol))
    for root, dmask, original in [("M", turn(FULL), "QQQ"), ("F", fed, "SPY")]:
        variants = {k: v for k, v in GROUPS.items() if k != "reference"}
        variants.update({original: [original], "fit": [nominees[root+".fit"]]})
        for d in FULL[dmask]:
            for key, names in variants.items():
                rows.extend([(root+"."+key, d, s) for s in names])
    return pd.DataFrame(rows, columns=["rule", "date", "symbol"])


def mark(intended, hourly, tape):
    keys = ["date", "symbol"]
    x = intended.copy()
    family = x.rule.str[0]
    for j, field in enumerate(["enter", "leave"]):
        m = family.map({k: v[j] for k, v in ENDPOINTS.items()})
        h = family.map({k: v[j+2] for k, v in ENDPOINTS.items()})
        index = pd.MultiIndex.from_frame(x[keys].assign(minute=m))
        x[field+"_print"] = tape["first"].reindex(index).values
        x[field+"_wait"] = tape["wait"].reindex(index).values
        idx = pd.MultiIndex.from_frame(x[keys].assign(hour=h))
        x[field+"_hour"] = hourly.open.reindex(idx).values
    x["trf_bp"] = (x.leave_print/x.enter_print-1)*1e4
    x["hourly_bp"] = (x.leave_hour/x.enter_hour-1)*1e4
    x["trf_entry"] = x.enter_print.notna().astype(int)
    x["trf_exit"] = x.leave_print.notna().astype(int)
    x["period"] = np.where(x.date <= FROZEN, "overlap", "extension")
    keep = ["period", "rule", "date", "symbol", "trf_bp", "hourly_bp",
            "trf_entry", "trf_exit", "enter_wait", "leave_wait"]
    return x[keep].sort_values(["rule", "date", "symbol"])


def summarize(events):
    rows = []
    for (period, rule), group in events.groupby(["period", "rule"]):
        tape = group.trf_bp
        both = tape.notna() & group.hourly_bp.notna()
        matched = group.loc[both]
        all_day = tape.notna().groupby(group.date).all()
        fast = (group.enter_wait < 12) & (group.leave_wait < 12)
        avg = tape.groupby(group.date).mean()[all_day]
        all_hours = group.hourly_bp.notna().groupby(group.date).all()
        hourly = group.hourly_bp.groupby(group.date).mean()[all_hours]
        rows.append(dict(period=period, rule=rule, events=len(all_day), legs=len(group),
            both_prints=int(tape.count()), complete_events=int(all_day.sum()),
            matched_pct=100*tape.notna().mean(), complete_pct=100*all_day.mean(),
            matched_fast=int(fast.sum()), trf_mean_bp=tape.mean(), trf_median_bp=tape.dropna().median(),
            trf_full_event_bp=avg.mean(), trf_positive=int((avg > 0).sum()),
            hourly_bp=group.hourly_bp.mean(), hourly_marks=group.hourly_bp.count(),
            hourly_complete=len(hourly), hourly_complete_bp=hourly.mean(),
            hourly_positive=int((hourly > 0).sum()), hourly_less_best_bp=hourly.drop(
                hourly.nlargest(1).index).mean(), shared_marks=len(matched),
            paired_hourly_bp=matched.hourly_bp.mean(), paired_trf_bp=matched.trf_bp.mean(),
            signs_agree=int((matched.hourly_bp*matched.trf_bp > 0).sum())))
    return pd.DataFrame(rows)


def coverage(tape):
    sizes = {k: len(v) for k, v in GROUPS.items() if k != "reference"}
    data = tape.reset_index()
    data["group"] = data.symbol.map(ETF_CLASS)
    rows = []
    for region, days in SPLITS.items():
        sample = data.loc[data.date.isin(days)]
        for (group, minute), t in sample.groupby(["group", "minute"]):
            possible = len(days)*sizes[group]
            rows.append(dict(period=region, group=group, minute=minute, possible=possible,
                seen=len(t), coverage_pct=100*len(t)/possible, median_wait=t.wait.median(),
                in_12s_pct=100*t.wait.lt(12).sum()/possible, last_12s_pct=100*t.age.lt(12).sum()/possible))
    return pd.DataFrame(rows)


def run(root=OUT):
    main = read_panel(CACHE/"runs"/"test"/"primary.parquet")
    selection = pd.read_csv(root/"selection.csv").set_index("account").symbol.to_dict()
    hourly, tape, gaps = tables()
    decision, compare, a, b, fed = infer_signals(hourly, tape, selection)
    signals = compare_sources(main, decision, compare, a, b)
    events = mark(intents(decision, selection, fed), hourly, tape)
    assert events.date.between(FIRST, STOP).all()
    assert not events.duplicated(["rule", "date", "symbol"]).any()
    assert events.loc[events.rule == "H.fed", "hourly_bp"].isna().all()
    unavailable = set((x.date, x.symbol, x.hour) for x in gaps.itertuples())
    for missing in events[events.rule.ne("H.fed") & events.hourly_bp.isna()].itertuples():
        assert any((missing.date, missing.symbol, h) in unavailable
                   for h in ENDPOINTS[missing.rule[0]][2:])
    target = root/"test"
    publish(gaps, target/"extension_gaps.csv")
    publish(events, target/"extension_events.csv.gz")
    publish(signals, target/"extension_signals.csv")
    publish(summarize(events), target/"extension_marks.csv")
    publish(coverage(tape), target/"extension_coverage.csv")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    run(**vars(cli.parse_args()))
