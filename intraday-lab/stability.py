"""One-at-a-time perturbations. No tuning or selection based on these rows."""
from argparse import ArgumentParser
from dataclasses import replace
import numpy as np
import pandas as pd

from account import BASE, Scenario, replay
from cycle import orders as calendar_orders, turn
from history import Tape
from market import FUNDS, Intent, MinuteBook, OUT, screen_history, stock_history
from run import SPLIT
from signals import panel, screens
from sources import verify
from stats import (compounds, summarize)


def breadth(book, *, begin=1, decision=60, end=385, threshold=0.):
    symbols=sorted(FUNDS)
    px=np.column_stack([book.prior(s,decision) for s in symbols])
    opening=np.column_stack([book.prior(s,begin) for s in symbols])
    move=px/opening-1
    mask=np.isfinite(move).all(1)&(move>threshold/1e4).all(1)&book.cal.full
    rows=[]
    for i in np.flatnonzero(mask):
        j=move[i].argmax()
        rows.append(Intent(i,symbols[j],decision,decision,end,px[i,j],score=move[i,j]))
    return rows


def qqq(book,entry=5,end=385):
    price=book.prior("QQQ",entry)
    valid=np.isfinite(price)&turn(book.cal.dates)&book.cal.full
    return [Intent(i,"QQQ",entry,entry,end,price[i]) for i in np.flatnonzero(valid)]


def variants(book,rule):
    if rule=="M.B.QQQ":
        primary=calendar_orders(book,"B","QQQ")
        mask=turn(book.cal.dates)
        if qqq(book)!=[o for o in primary if mask[o.day]]:
            raise ValueError("M.B.QQQ event mismatch")
        yield "original",1,qqq(book)
        for k in (3,10):
            yield f"entry_{k}",1,qqq(book,entry=k)
        for k in (380,388):
            yield f"exit_{k}",1,qqq(book,end=k)
    elif rule=="B.S":
        original=screens(book)["B.S"]
        if breadth(book)!=original:
            raise ValueError("B.S instructions differ")
        yield "original",1,original
        for key,pair in (("begin",(2,5)),("decision",(55,65)),("end",(380,388)),
                         ("threshold",(-5,5))):
            for value in pair:
                yield f"{key}_{value}",1,breadth(book,**{key:value})
    elif rule=="C.X":
        original=panel(book)["C.X"]
        yield "original",3,original
        for k in (1.5,2.5):
            yield f"ratio_{k}",3,panel(book,breakout_ratio=k)["C.X"]
        for k in (2,4):
            yield f"slots_{k}",k,panel(book,breakout_slots=k)["C.X"]
        for k in (380,388):
            yield f"exit_{k}",3,[replace(o,exit=k) for o in original]
    else:
        raise ValueError(rule)


def run_cases(book,rule):
    stock=rule=="C.X"
    a,b=SPLIT["C" if stock else "B"][2]
    selected=(book.cal.dates>=a)&(book.cal.dates<=b)
    tape=Tape(book.cal) if stock else book
    fixed=set()
    rows,results=[],[]
    for label,slots,pool in variants(book,rule):
        requested=[o for o in pool if selected[o.day]]
        keys={(o.day,o.symbol) for o in requested}
        if len(keys)!=len(requested):
            raise ValueError("Duplicate trade intent")
        if label=="original":
            fixed=keys
        if stock:
            for o in requested:
                tape.add(o.day,o.symbol,book.bars[o.symbol],o.day)
        accounts=[]
        for sc in (BASE,Scenario("stress",stress=True),Scenario("accident",outage_loss=True)):
            accounts.append(replay(tape,requested,a,b,sc,slots=slots,stock=stock))
        base,stress,accident=accounts
        x=base.daily.ret
        data=base.daily[["orders","fills","ret"]].copy()
        data["stress"]=stress.daily.ret
        data["accident"]=accident.daily.ret
        results.append(data.reset_index().assign(rule=rule,variant=label))
        rows.append(dict(rule=rule,variant=label,intersection=len(keys&fixed),
                         union=len(keys|fixed),same_pct=100*len(keys&fixed)/len(keys|fixed),
                         **summarize(base),stress_pct=100*compounds(stress.daily.ret),
                         outage_5pct_pct=100*compounds(accident.daily.ret),
                         ex_top5_pct=100*compounds(x.drop(x.nlargest(5).index))))
    return pd.DataFrame(rows),pd.concat(results,ignore_index=True)


def run():
    screen=screen_history()
    reports=[run_cases(screen,name) for name in ("B.S","M.B.QQQ")]
    del screen
    cal,bars,_=stock_history()
    reports.append(run_cases(MinuteBook(cal,bars),"C.X"))
    root=OUT/"stability"
    root.mkdir(exist_ok=True,parents=True)
    for position,key in enumerate(["summary","daily"]):
        result=pd.concat([pair[position] for pair in reports],ignore_index=True)
        result.to_csv(root/(key+".csv"),index=False,date_format="%Y-%m-%d",
                      float_format="%.12g" if key=="daily" else "%.9g")
    print("Fixed one-at-a-time checks:",root)


if __name__=="__main__":
    cli=ArgumentParser(description=__doc__)
    cli.add_argument("--verified",action="store_true",help="skip rehash after a source check")
    args=cli.parse_args()
    if not args.verified:
        verify(True,["panel","screens"])
    run()
