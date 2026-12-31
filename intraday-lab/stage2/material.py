"""Non-earnings 8-K follow-up. Every rule re-ranks the same X.sec candidates.

All previously frozen calendar, identity, turnover and execution assumptions
apply. Compare with plain and earnings breakouts, keeping all six windows
separate. No use of post-event language, sentiment or publication outcomes.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import earlier
import gap_edges
import later
from material_io import KEY, CAL, facts, stock_days
import news_pools as pools
import resolution
from scoring import OUT, infer, publish
import summer

UNIVERSES = ("original", "thin", "union")
CHECKS = ("X.sec", "N.break")
NEW = "C.public"
PERIODS = [*pools.SEGMENTS, "summer", "later"]
CASES = ["base", "stress", "stress_late", "stock15", "10k"]
FIVE = ["c14", "cap15", *summer.MARKS[2:]]
ONE = ["c14", "cap15", *pools.PRINTS]
ORDER = ["date", "symbol", "position", "cik", "status"]


def prices(d):
    """Attach clocks only after the news and ranking inputs are fixed."""
    selection = d[KEY]
    first = d[d.window.isin(pools.SEGMENTS)]
    out = []
    for m, g in first.groupby(first.date.dt.strftime("%Y-%m")):
        x = earlier.read(CAL, m, "opening")
        x["date"] = CAL.dates[x.i]
        sub = g[KEY].merge(x[KEY+ONE], on=KEY, how="inner", validate="1:1")
        assert len(sub) == len(g)
        out.append(sub)
    months = [(*span, summer.window(v)[0].dates, summer.src.FOLDER/f"{v}.parquet")
              for v, span in summer.USE.items()]
    months.append((later.START, later.DAYS[-1], later.DAYS, later.DEST/"intraday.parquet"))
    recent = []
    for lo, hi, dates, path in months:
        t = pd.read_parquet(path, columns=["symbol", "day", *FIVE])
        t["date"] = dates[t.day]
        keys = selection[selection.date.between(lo, hi)]
        sub = keys.merge(t[KEY+FIVE], on=KEY, how="inner", validate="1:1")
        assert len(sub) == len(keys)
        recent.append(sub)
    one = pd.concat(out, ignore_index=True).set_index(KEY, verify_integrity=True)
    five = pd.concat(recent, ignore_index=True).set_index(KEY, verify_integrity=True)
    assert len(one)+len(five) == len(d)
    for data in [one, five]:
        assert data.c14.ge(10).all() and data.cap15.ge(1).all()
    return one, five


def choose(t, name, pool):
    if pool not in UNIVERSES or name not in (*CHECKS, NEW):
        raise KeyError((pool, name))
    # 'position' is the complete, ex ante X.sec ordering by RV and ticker,
    # including eligible replacements, before imposing any three-seat cap.
    z = t[t.band.eq("low" if pool == "thin" else "regular")] if pool != "union" else t
    if name == "N.break":
        z = z[z.results.notna()]
    elif name == NEW:
        z = z[z.status.eq("qualifies")]
    picked = z.sort_values(["date", "position"]).groupby("date", sort=False).head(3).copy()
    if name == NEW:
        assert picked.results.isna().all() and picked.accession.notna().all()
    picked["event"] = "" if name == "X.sec" else picked["results" if name == "N.break" else "accession"]
    return picked.assign(rule=name)


def schedule(picked, marks, minute):
    g = picked.join(marks, on=KEY, validate="1:1")
    assert g.c14.notna().all()
    if not minute:
        return g
    plans = []
    for x in g.itertuples():
        p = earlier.Order(x.i, x.symbol, 15, 16, 385, x.c14, int(x.cap15), -x.position,
                          earlier.group_code(x.sic), x.event, np.nan)
        early = earlier.PrintPair(x.o16, x.v16, x.x385, x.v385, x.t385)
        late = earlier.PrintPair(x.o20, x.v20, x.x387, x.v387, x.t387)
        plans.append(earlier.Observation(p, early, late))
    return plans


def anchors(root, window):
    daily, fills, misses = gap_edges.controls(root, window)
    refs = {(n, "original"): resolution.base_book(daily, fills, misses, n, "original") for n in CHECKS}
    minute = window in pools.SEGMENTS
    family = "rerank" if minute else "resolution"
    def source(name):
        x = pd.read_csv(root/"test"/(family+"_"+name), low_memory=False,
                        float_precision="round_trip", keep_default_na=False)
        return x[x.window.eq(window)]
    paths = source("daily.csv.gz").set_index("date")
    paths.index = pd.DatetimeIndex(paths.index)
    if minute:
        a, b = source("trades.csv.gz"), source("missed.csv")
        for rule in CHECKS:
            for p in UNIVERSES[1:]:
                refs[rule, p] = resolution.base_book(paths, a, b, rule, p)
    else:
        t = source("orders.csv.gz")
        for rule in CHECKS:
            for p in UNIVERSES[1:]:
                series = {"base": paths[f"5/5/{rule}/{p}/base"]}
                q = t.loc[t.rule.eq(rule) & t.pool.eq(p), KEY+["reason", "qty"]]
                refs[rule, p] = (series, q.sort_values(KEY).reset_index(drop=True))
    return daily.index, refs


def paths(t, root, checks_only=False):
    one, five = prices(t)
    schedules = {}
    for w in PERIODS:
        days, refs = anchors(root, w)
        minute = w in pools.SEGMENTS
        cash = pools.settle_book(CAL, w) if minute else None
        schedules[w] = (days, refs, cash, one if minute else five)
    daily, summaries, years, records, inference, split = {}, [], [], [], [], []
    for phase in (CHECKS, (NEW,)):
        if phase == (NEW,) and checks_only:
            return
        for w in PERIODS:
            days, ref, cash, marks = schedules[w]
            cases = [*CASES, "partial"] if cash is not None else CASES
            part = t[t.window.eq(w)]
            out = daily.setdefault(w, {})
            for name in phase:
                for p in UNIVERSES:
                    picked = choose(part, name, p)
                    fixed = schedule(picked, marks, cash is not None)
                    for case in cases:
                        r, orders = resolution.account(fixed, name, case, days, cash)
                        if name in CHECKS and case == "base":
                            resolution.check_control(ref[name, p], r, orders, case)
                        out[f"{name}/{p}/{case}"] = r
                        if not len(orders):
                            orders = orders.assign(date=pd.Series(dtype="datetime64[ns]"))
                        log = orders.merge(picked[ORDER+["room", "event"]], on=KEY, how="left", validate="1:1")
                        assert log.cik.notna().all()
                        labels = dict(window=w, rule=name, pool=p)
                        stats = resolution.summarize(r, log, 10_000. if case == "10k" else 30_000.)
                        summaries.append(dict(**labels, scenario=case, **stats))
                        if case == "base":
                            if len(log):
                                records.append(log.assign(**labels))
                            for y, d in r.groupby(r.index.year):
                                trades = log[log.date.dt.year.eq(y) & log.qty.gt(0)]
                                years.append(dict(**labels, year=y, days=len(d), active=trades.date.nunique(),
                                    trades=len(trades), net_usd=trades.pnl.sum(), total_pct=((1+d).prod()-1)*100))
                            if name == "X.sec" and p == "thin":
                                for label, obs in [("qualifies", log[log.status.eq("qualifies")]),
                                                   ("rest", log[log.status.ne("qualifies")])]:
                                    split.append(dict(window=w, group=label, selected=len(obs),
                                        trades=obs.qty.gt(0).sum(), net_usd=obs.pnl.sum()))
            if phase == CHECKS:
                print("Verified six original breakout schedules", w, flush=True)
            elif w in ("test", "earlier"):
                sample = {}
                for p in UNIVERSES:
                    key = f"{NEW}/{p}"
                    value = out[key+"/base"]
                    sample[key] = value
                    for n in CHECKS:
                        sample[key+"/minus_"+n] = value-out[f"{n}/{p}/base"]
                inference.append(infer(sample, "other_filings").assign(window=w))
    charts = [pd.DataFrame(x).reset_index(names="date").assign(window=w) for w, x in daily.items()]
    return {"summary.csv": pd.DataFrame(summaries), "orders.csv.gz": pd.concat(records, ignore_index=True),
        "daily.csv.gz": pd.concat(charts, ignore_index=True), "years.csv": pd.DataFrame(years),
        "inference.csv": pd.concat(inference, ignore_index=True), "attribution.csv": pd.DataFrame(split)}


def run(root=OUT, checks_only=False):
    frame = stock_days(root)
    if checks_only:
        paths(frame.assign(status="control"), root, True)
        return
    t, docs = facts(frame)
    results = paths(t, root)
    results["eligibility.csv.gz"] = t.drop(columns="i")
    results["decisions.csv.gz"] = docs
    for dest, data in results.items():
        publish(data, root/"test"/("material_"+dest), precision="%.16g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--checks-only", action="store_true")
    run(**vars(cli.parse_args()))
