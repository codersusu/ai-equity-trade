"""Retain the opening-data requirement, vary the full-day and size screens.

PLAN section 20. The fixed $9,000 check uses only five minutes that have
already ended. When a screen passes, the normal portfolio simulator sizes
the actual order independently from cash, price, turnover and share limits.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from gap_edges import (KEYS, account, controls, long_history, orders_frame,
                       short_history)
import news_pools as pools
from scoring import OUT, infer, publish

NAMES = ("N.up", "N.down", "N.break", "X.sec")
GROUPS = ("original", "opening", "capacity", "combined")
CASES = ("base", "stress", "stress_late", "stock15")
FIELDS = "date symbol rv band room gap early breakout accession".split()


def broad(g, days):
    if "rich" in g:
        allow = g.rich & g.sic.gt(0) & g.cik.gt(0)
    else:
        allow = g.ready & g.dv15.ge(500000.) & g.issuer_ok
    assert (allow & g.liquidity.ge(20e6)).equals(g.sec)
    trigger = g.breakout | (g.accession.notna() & g.early.gt(0) & g.gap.abs().between(.02, .20))
    sample = g.loc[allow & g.rv.ge(2.) & trigger].copy()
    sample["date"] = days[sample.i]
    sample["event"] = sample.accession.fillna("")
    demand = np.floor(9000./sample.c14)
    sample["room"] = demand.ge(1.) & sample.cap15.ge(demand)
    sample["band"] = np.select([sample.sec, sample.liquidity.notna()], ["regular", "low"], default="unknown")
    assert sample.rv.ge(2.).all() and not sample.duplicated(KEYS).any()
    return sample


def ranked(t, name):
    """Neither prices nor fill states from the order minute are visible here."""
    if name not in NAMES:
        raise ValueError(name)
    x = t[FIELDS]
    announce = x.accession.notna()
    high = announce & x.early.gt(0.)
    mask = {"N.up": high & x.gap.between(.02, .20), "N.down": high & x.gap.between(-.20, -.02),
            "N.break": announce & x.breakout, "X.sec": x.breakout}[name]
    y = x.loc[mask].sort_values(["date", "rv", "symbol"], ascending=[True, False, True])
    y = y[KEYS+["band", "room"]].copy()
    y["position"] = y.groupby("date", sort=False).cumcount()+1
    return y


def top(y, mode):
    if mode not in GROUPS:
        raise ValueError(mode)
    gate = y.band.eq("regular") if mode in ("original", "capacity") else y.position.gt(0)
    if mode in ("capacity", "combined"):
        gate = gate & y.room
    return y.loc[gate].groupby("date", sort=False).head(3).index


def reconcile(w, ref, rule, case, r, success, failed):
    original, fills, misses = ref
    np.testing.assert_allclose(r, original[f"{rule}/{case}"], atol=1e-14, rtol=0.)
    if case == "base":
        for calculated, reference, fields in [(success, fills, KEYS+["event", "qty"]),
                                             (failed, misses, KEYS+["reason"])]:
            x = calculated[fields].copy()
            if len(x):
                x["date"] = x.date.dt.strftime("%Y-%m-%d")
            y = reference.loc[reference.rule.eq(rule), fields]
            assert x.to_numpy().tolist() == y.to_numpy().tolist(), (w, rule, fields)


def examine(root, inputs):
    results, logs, universe, daily, tests = [], [], [], [], []
    for w, days, data, prices, cash in inputs:
        ref = controls(root, w)
        assert ref[0].index.equals(days)
        cases = CASES if cash is None else (*CASES, "partial")
        paths, calls = {}, {}
        # First reproduce every original decision, daily path and base fill.
        for mode in GROUPS:
            for rule in NAMES:
                items = ranked(data, rule)
                if mode == "original":
                    universe.append(items.assign(window=w, rule=rule))
                ix = top(items, mode)
                planned = data.loc[ix].assign(rule=rule)
                base = top(items, "original")
                if cash is None:
                    fixed = planned.join(prices, validate="1:1")
                else:
                    fixed = list(pools.attach(planned, prices, rule))
                for case in cases:
                    r, fills, misses = account(fixed, rule, case, days, cash)
                    assert r.index.equals(days) and len(fills)+len(misses) == len(ix)
                    log = orders_frame(fills, misses)
                    if mode == "original":
                        reconcile(w, ref, rule, case, r, fills, misses)
                    labels = dict(window=w, rule=rule, pool=mode)
                    key = f"{rule}/{mode}"
                    paths[f"{key}/{case}"] = r
                    equity = np.cumprod(np.r_[1., 1+r.to_numpy()])
                    amount = log.pnl.sum()
                    np.testing.assert_allclose((equity[-1]-1)*30000, amount, atol=1e-6, rtol=1e-12)
                    results.append(dict(**labels, scenario=case, days=len(r), signals=len(ix),
                        common=ix.isin(base).sum(), active=fills.date.nunique(), trades=len(fills),
                        missed=len(misses), unresolved=log.outage.sum(),
                        regular=planned.band.eq("regular").sum(), low=planned.band.eq("low").sum(),
                        unknown=planned.band.eq("unknown").sum(), room=planned.room.sum(),
                        gross_usd=log.gross.sum(), costs_usd=log.costs.sum(), net_usd=amount,
                        total_pct=(equity[-1]-1)*100, max_dd_pct=(equity/np.maximum.accumulate(equity)-1).min()*100,
                        ex_five_pct=((1+r.drop(r.nlargest(5).index)).prod()-1)*100))
                    if case == "base":
                        detail = log.merge(items, on=KEYS, validate="1:1", how="left")
                        assert detail.position.notna().all()
                        logs.append(detail.assign(**labels))
                        if mode != "original":
                            calls[key] = r
                            calls[key+"/difference"] = r-paths[rule+"/original/base"]
            if mode == "original":
                print("Verified original capacity controls", w, len(NAMES)*len(cases), "paths", flush=True)
        if w in ("earlier", "test"):
            assert len(calls) == 24
            tests.append(infer(calls, "opening_capacity").assign(window=w))
        daily.append(pd.DataFrame(paths).reset_index(names="date").assign(window=w))
        print("Opening capacity", w, len(paths), "paths", flush=True)
    return results, logs, universe, daily, tests


def run(root=OUT, streams=None):
    if streams is None:
        streams = (long_history(True, broad), long_history(False, broad), short_history(broad))
    bundle = [examine(root, gen) for gen in streams]
    results, logs, universe, daily, tests = [sum(parts, []) for parts in zip(*bundle, strict=True)]
    out = root/"test"
    publish(pd.DataFrame(results), out/"capacity_summary.csv", precision="%.14g")
    publish(pd.concat(logs, ignore_index=True), out/"capacity_orders.csv.gz", precision="%.13g")
    publish(pd.concat(universe, ignore_index=True), out/"capacity_candidates.csv.gz")
    # Five-minute data cannot identify a partial fill in the entrance minute.
    # Preserve missing columns there instead of inserting a zero return.
    publish(pd.concat(daily, ignore_index=True), out/"capacity_daily.csv.gz", precision="%.16g")
    publish(pd.concat(tests, ignore_index=True), out/"capacity_inference.csv", precision="%.14g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    run(**vars(cli.parse_args()))
