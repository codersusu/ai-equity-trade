"""Fixed last/first-three exchange sessions. Descriptive only, after B.S.

Separate dividend-adjusted overnight and daytime changes and the actual
shorter clock used in the cash-account replay. The exchange calendar, not
file coverage or the chosen sample boundary, defines a turn.
"""
from argparse import ArgumentParser

import numpy as np
import pandas as pd

from account import ALL, EXTRA, replay
from market import (CACHE, OUT, RAW, FUNDS, Intent, MinuteBook, screen_history,
                    sessions, spy_history, valid_ohlc, yahoo)
from run import SPLIT, PERIODS
from sources import verify
from stats import (circular, concentration, holm, performance, summarize)


def turn(dates):
    all_days=sessions("2006-12-01","2027-01-15").dates
    i=all_days.get_indexer(dates)
    if (i<0).any():
        raise ValueError("Non-session dates")
    month=all_days.to_period("M")
    rank=pd.Series(np.arange(len(month))).groupby(month).cumcount().to_numpy()
    last=~month.duplicated(keep="last")
    return (last | (rank<3))[i]


def components(s,cal,mask):
    dates=cal.dates
    days=sessions("2006-12-01","2027-01-15").dates
    d=yahoo(RAW/f"{s}_1d.json").reindex(days)
    if d.loc[dates].split.ne(1).any():
        raise ValueError("Check daily splits")
    prev=(d.close.shift()-d.dividend).reindex(dates)
    local=d.loc[dates]
    known=mask & cal.full & valid_ohlc(local) & prev.gt(0).to_numpy()
    x=local.loc[known]
    prior=prev.loc[known]
    overnight=(x.open-prior)/prior
    day=(x.close-x.open)/prior
    total=x.close/prior-1
    if not len(total) or not np.allclose(day+overnight,total):
        raise ValueError("Close-to-close decomposition")
    return dict(observed=len(total),gap_bp=overnight.mean()*1e4,
                day_contribution_bp=day.mean()*1e4,close_close_bp=total.mean()*1e4,
                intraday_bp=(x.close/x.open-1).mean()*1e4)


def orders(book,kind,s):
    if kind=="A":
        ref=book.bars[s].close[:,3]
        decision=4
    elif kind=="B":
        ref=book.prior(s,5)
        decision=5
    else:
        raise ValueError("Invalid source")
    ok=np.isfinite(ref) & book.cal.full
    return [Intent(i,s,decision,5,385,ref[i]) for i in np.flatnonzero(ok)]


def main(preview):
    folder=(CACHE/"preliminary" if preview else OUT)/"cycle"
    folder.mkdir(exist_ok=True,parents=True)
    records,results,years,account,check,leg=[],[],[],[],[],[]
    for source in "AB":
        stages=PERIODS[:2] if preview else PERIODS
        boundary=SPLIT[source][len(stages)-1][-1]
        if source=="A":
            cal,bars,_=spy_history()
            cal=cal.before(boundary)
            book=MinuteBook(cal,{"SPY":bars["SPY"].first(len(cal.dates))})
        else:
            book=screen_history(boundary)
            cal=book.cal
        mask=turn(cal.dates)
        for s in (("SPY",) if source=="A" else FUNDS):
            rule=f"M.{source}.{s}"
            pool=orders(book,source,s)
            for tag,(start,end) in zip(stages,SPLIT[source][:len(stages)], strict=True):
                period=(cal.dates>=start)&(cal.dates<=end)
                for label,flag in (("other",~mask),("turn",mask)):
                    chosen=[o for o in pool if flag[o.day]]
                    x=replay(book,chosen,start,end)
                    pos=period & flag
                    rec=dict(rule=rule,period=tag,window=label,
                             scheduled=pos.sum(),full=(pos & cal.full).sum(),
                             **components(s,cal,pos),**summarize(x))
                    records.append(rec.copy())
                    if tag!="holdout" or label!="turn":
                        continue
                    rec.update(concentration(x))
                    rec.update(circular(x.daily.ret))
                    for sc in ALL+(EXTRA if source=="B" else []):
                        other=x if sc.name=="base" else replay(book,chosen,start,end,sc)
                        check.append(dict(rule=rule,scenario=sc.name,**summarize(other)))
                        if sc.name!="base":
                            rec[sc.name+"_pct"]=100*((1+other.daily.ret).prod()-1)
                    results.append(rec)
                    for year,g in x.daily.groupby(x.daily.index.year):
                        years.append(dict(rule=rule,year=year,trades=int(g.fills.sum()),**performance(g.ret)))
                    d=x.daily[["ret","orders","fills","exposure"]].copy()
                    d["scheduled"]=mask[period].astype(int)
                    d["full"]=cal.full[period].astype(int)
                    account.append(d.reset_index().assign(rule=rule))
                    leg.append(x.trades[["date","qty","entry_sec","exit_sec","outage","gross_bp",
                                         "net_bp","contribution"]].assign(rule=rule))
    pd.DataFrame(records).to_csv(folder/"periods.csv",index=False,float_format="%.8g")
    if not preview:
        table=pd.DataFrame(results)
        if table.rule.nunique()!=4 or len(table)!=4:
            raise ValueError("Expected 4 calendar diagnostics")
        table["holm_4_p"]=holm(table.p)
        for key,z in [("summary",table),("years",pd.DataFrame(years)),("stress",pd.DataFrame(check)),
                      ("daily",pd.concat(account)),("orders",pd.concat(leg))]:
            z.to_csv(folder/f"{key}.csv",index=False,date_format="%Y-%m-%d",
                     float_format="%.12g" if key in ("daily","orders") else "%.8g")
    print("Calendar decomposition:",folder)


if __name__=="__main__":
    cli=ArgumentParser(description=__doc__)
    cli.add_argument("--preliminary",action="store_true")
    cli.add_argument("--verified",action="store_true",help="skip rehash after a source check")
    args=cli.parse_args()
    if not args.verified:
        verify(True,["spy","screens"])
    main(args.preliminary)
