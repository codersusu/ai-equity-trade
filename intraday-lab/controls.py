"""Decompose B.S net selection, timing and order minimums. No alpha search."""
from argparse import ArgumentParser

import numpy as np
import pandas as pd

from account import replay
from market import OUT, FUNDS, Intent, screen_history
from run import SPLIT
from signals import screens
from sources import verify
from stats import (circular,compounds,performance)

WINDOW=SPLIT["B"][2]
EVENT=pd.Timestamp("2025-04-09")
SAVE=OUT/"cycle"


def baskets(book):
    # Information set is defined by the signal clocks only. Fills are later.
    names=sorted(FUNDS)
    start=np.column_stack([book.prior(s,1) for s in names])
    end=np.column_stack([book.prior(s,60) for s in names])
    complete=np.isfinite(start+end).all(axis=1) & book.cal.full
    rising=(end>start).all(axis=1) & complete
    return {label:[Intent(i,s,60,60,385,end[i,j]) for i in np.flatnonzero(mask)
                   for j,s in enumerate(names)]
            for label,mask in [("all",complete),("same",rising)]}


def matched(book):
    winner=screens(book)["B.S"]
    selection=baskets(book)
    if {o.day for o in winner}!={o.day for o in selection["same"]}:
        raise ValueError("Basket selection mismatch")
    base=replay(book,winner,*WINDOW)
    days=base.daily
    paths=dict(winner=days.ret)
    execs=dict(winner=[base])
    for label,orders in selection.items():
        basket=replay(book,orders,*WINDOW,slots=3,stock=False)
        single=[replay(book,[o for o in orders if o.symbol==s],*WINDOW) for s in sorted(FUNDS)]
        paths[label+"_basket"]=basket.daily.ret
        execs[label+"_basket"]=[basket]
        paths[label+"_average"]=sum(x.daily.ret for x in single)/3
        execs[label+"_average"]=single
    daily=pd.DataFrame(paths)
    daily["eligible"]=execs["all_basket"][0].daily.orders.gt(0).astype(int)
    daily["positive"]=days.orders.gt(0).astype(int)
    results,paired=[],[]
    for label,series in paths.items():
        legs=execs[label]
        costs=sum((a.trades.gross-a.trades.pnl).sum() for a in legs)/len(legs)
        active=pd.concat([z.daily.fills.gt(0) for z in legs],axis=1).any(axis=1)
        results.append(dict(strategy=label,active=active.sum(),accounts=len(legs),
                            signals=sum(int(a.daily.orders.sum()) for a in legs),
                            trades=sum(len(a.trades) for a in legs),
                            missed=sum(len(a.missed) for a in legs),
                            unknown=sum(int(a.trades.outage.sum()) for a in legs),
                            mean_cost_per_account_usd=costs,
                            without_Apr9_pct=100*compounds(series.drop(EVENT)),
                            **performance(series)))
    active=dict((r["strategy"],r["active"]) for r in results)
    for first,second,tag in [
            ("winner","same_basket","pick_vs_three_orders"),
            ("winner","same_average","pick_vs_random_single"),
            ("same_basket","all_basket","timing_with_three_orders"),
            ("same_average","all_average","timing_with_random_single"),
            ("winner","all_average","combined_vs_random_single")]:
        scale=active[first]/active[second]
        diff=daily[first]-scale*daily[second]
        for case in ("all","without_Apr9"):
            x=diff if case=="all" else diff.mask(diff.index==EVENT,0.)
            paired.append(dict(comparison=tag,case=case,first=first,second=second,
                               scale=scale,mean_day_delta_bp=1e4*x.mean(),**circular(x)))
    return daily,pd.DataFrame(results),pd.DataFrame(paired)


def main():
    daily,summary,pairs=matched(screen_history())
    path=OUT/"daily.csv"
    if path.exists():
        published=pd.read_csv(path,parse_dates=["date"])
        r=published.loc[published.rule=="B.S"].set_index("date").ret
        if not daily.index.equals(r.index):
            raise ValueError("Published dates differ")
        np.testing.assert_allclose(daily.winner,r,atol=1e-12,rtol=0.)
    SAVE.mkdir(exist_ok=True,parents=True)
    daily.to_csv(SAVE/"control_daily.csv",float_format="%.12g")
    summary.to_csv(SAVE/"control_summary.csv",index=False,float_format="%.9g")
    pairs.to_csv(SAVE/"control_pairs.csv",index=False,float_format="%.9g")


if __name__=="__main__":
    cli=ArgumentParser(description=__doc__)
    cli.add_argument("--verified",action="store_true",help="skip rehash after a source check")
    if not cli.parse_args().verified:
        verify(True,["screens"])
    main()
