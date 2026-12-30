"""One fixed turn-of-the-month rule on nine funds, seven calendars.

Compare local daily auctions with identical unit notional. These are diagnostic
price ratios, not foreign currency or settlement-aware account simulations.
"""
import argparse
import csv
from pathlib import Path
import numpy as np
import pandas as pd
import exchange_calendars as xc

from cycle_history import monthly
from linkage import STAGES
from market import OUT, RAW, valid_ohlc, yahoo
from sources import fetch, FUNDS
from stats import (circular, compounds, holm, performance)
from world import MARKETS

SAVE=OUT/"world_cycle"


def acquire(offline):
    names=set()
    for file in ("inputs.csv","linkage_inputs.csv","global_inputs.csv"):
        with Path(file).open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if not r["file"].endswith("_1d.json"):
                    continue
                fetch(r,offline)
                names.add(r["file"].split("_")[0])
    if names!=set(MARKETS):
        raise ValueError(f"Universe difference {names ^ set(MARKETS)}")


def masks(venue):
    ny=venue=="XNYS"
    c=xc.get_calendar(venue,start="2006-01-01" if ny else "2008-01-01",
                      end="2027-01-31" if ny else "2026-12-31")
    dates=c.sessions_in_range("2009-12-01","2026-04-30")
    month=dates.to_period("M")
    first_three=pd.Series(month).groupby(month).cumcount().to_numpy()<3
    last=~month.duplicated(keep="last")
    full=~dates.isin(c.early_closes.union(c.late_opens))
    return dates,full,(last|first_three)


def evaluate(symbol,dates,full,turn,bar,stage,begin,end):
    use=(dates>=begin)&(dates<=end)
    local=dates[use]
    ok=valid_ohlc(bar)
    rate=(bar.close/bar.open-1).where(ok).to_numpy()
    signal=turn[use]&full[use]
    known=signal&ok[use]
    missing=signal&~ok[use]
    proxy=np.where(known,rate[use],0.)
    cost=MARKETS[symbol][-1]
    path=proxy-signal*cost/1e4
    net=pd.Series(path,index=local)
    annual=net.groupby(local.year).apply(lambda x: compounds(x.values))
    by_month=monthly(dates,turn,full,rate,use)
    months=local.to_period("M").nunique()
    paired=by_month.diff_bp/1e4
    ci=circular(paired,block=3)
    daily=pd.DataFrame(dict(date=local,symbol=symbol,ret=path,order=signal.astype(int),
                            unknown=missing.astype(int)))
    result=dict(symbol=symbol,venue=MARKETS[symbol][0],stage=stage,cost_bp=cost,
                orders=signal.sum(),known=known.sum(),unresolved=missing.sum(),
                large_active=(known & (np.abs(proxy)>.1)).sum(),
                gross_bp=proxy[known].mean()*1e4,median_gross_bp=np.median(proxy[known])*1e4,
                gross_pct=100*compounds(proxy),low_fee_pct=100*compounds(proxy-signal*.0005),
                stress_pct=100*compounds(proxy-signal*cost/5000),
                outage_5pct_pct=100*compounds(path-missing*.05),
                best_year=annual.idxmax(),positive_years=(annual>0).sum(),
                ex_best_year_pct=100*compounds(path[local.year!=annual.idxmax()]),
                ex_top5_pct=100*compounds(np.sort(path)[:-5]),
                paired_months=len(paired),rejected_months=months-len(paired),
                paired_diff_bp=paired.mean()*1e4,paired_low_bp=ci["low_bp"],paired_high_bp=ci["high_bp"],
                **performance(path),**circular(path))
    years=[]
    for year,g in daily.groupby(local.year):
        years.append(dict(symbol=symbol,stage=stage,year=year,
                          orders=g.order.sum(),unresolved=g.unknown.sum(),**performance(g.ret)))
    issues=[]
    for i in np.flatnonzero(missing | (known & (np.abs(proxy)>.10))):
        issues.append(dict(symbol=symbol,stage=stage,date=local[i],unknown=missing[i],
                           reason="unavailable" if missing[i] else "over_10pct",ret=path[i]))
    return result,daily,years,issues


def run():
    frames,all_rows,annual,flags=[],[],[],[]
    for name in MARKETS:
        dates,normal,change=masks(MARKETS[name][0])
        b=yahoo(RAW/f"{name}_1d.json").reindex(dates)
        for period in STAGES:
            r,history,years,q=evaluate(name,dates,normal,change,b,*period)
            all_rows.append(r)
            annual.extend(years)
            flags.extend(q)
            if period[0]=="holdout":
                frames.append(history)
    records=pd.DataFrame(all_rows)
    final=records[records.stage=="holdout"].copy()
    if len(final)!=9 or not final.symbol.is_unique:
        raise ValueError("Nine required")
    final["holm_9_p"]=holm(final.p)
    SAVE.mkdir(exist_ok=True,parents=True)
    for name,t in (("summary",final),("periods",records),("years",pd.DataFrame(annual)),
                   ("daily",pd.concat(frames)),("flags",pd.DataFrame(flags))):
        t.to_csv(SAVE/(name+".csv"),index=False,date_format="%Y-%m-%d",
                 float_format="%.12g" if name=="daily" else "%.9g")
    print("Fixed monthly calendar comparison:",SAVE)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--offline",action="store_true")
    acquire(cli.parse_args().offline)
    run()
