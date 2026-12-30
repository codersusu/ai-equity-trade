"""Calendar stability. Price decompositions and archived intraday execution.

The multi-year unit-notional proxy never supplies an execution to the minute
account. Both are post-selected diagnostics on the pre-specified four dates.
"""
from pathlib import Path
import numpy as np
import pandas as pd

from account import ALL, replay
from cycle import orders, turn
from market import OUT, RAW, FUNDS, LAST, MinuteBook, sessions, spy_history, valid_ohlc, yahoo
from stats import (circular, compounds, concentration, holm, performance, summarize)

WINDOWS=[
    ("early","2007-01-01","2013-12-31"),
    ("middle","2014-01-01","2019-12-31"),
    ("recent","2020-01-01","2026-03-31"),
    ("screens","2024-01-01",LAST),
    ("long","2007-01-01",LAST),
]


def monthly(days,is_turn,available,intraday,include):
    months=days.to_period("M")
    pairs=[]
    for month in months[include].unique():
        full=months==month
        x=full & available
        # A partial final month or even one missing eligible bar is excluded.
        if (full & ~include).any() or (x & ~np.isfinite(intraday)).any():
            continue
        a,b=intraday[x & is_turn],intraday[x & ~is_turn]
        if len(a) and len(b):
            pairs.append(dict(month=str(month),turn_n=len(a),other_n=len(b),
                              turn_bp=np.mean(a)*1e4,other_bp=np.mean(b)*1e4,
                              diff_bp=(np.mean(a)-np.mean(b))*1e4))
    return pd.DataFrame(pairs)


def history():
    # Build complete months even though the input data end on December 22.
    cal=sessions("2006-12-01","2026-12-31")
    dates=cal.dates
    target=turn(dates)
    root=OUT/"cycle"
    root.mkdir(exist_ok=True,parents=True)
    windows,means,records=[],[],[]
    for name in FUNDS:
        d=yahoo(RAW/f"{name}_1d.json").reindex(dates)
        previous=d.close.shift()-d.dividend
        if d.loc["2007":LAST].split.ne(1).any():
            raise ValueError(f"{name} split detected")
        valid=valid_ohlc(d) & previous.gt(0).to_numpy()
        gap=(d.open/previous-1).to_numpy()
        intraday=(d.close/d.open-1).where(valid).to_numpy()
        day=((d.close-d.open)/previous).to_numpy()
        for period,begin,end in WINDOWS:
            select=(dates>=begin)&(dates<=end)
            for tag,flag in (("turn",target),("other",~target)):
                in_sample=select & cal.full & flag
                known=in_sample & valid
                if not known.any():
                    raise ValueError("Coverage")
                proxy=np.where(known,intraday,0.)
                row=dict(symbol=name,sample=period,window=tag,normal=int(in_sample.sum()),
                         missing=int((in_sample & ~valid).sum()),gap_bp=gap[known].mean()*1e4,
                         day_contribution_bp=day[known].mean()*1e4,
                         intraday_bp=intraday[known].mean()*1e4,
                         close_close_bp=(gap[known]+day[known]).mean()*1e4)
                for expense in (0,3,7):
                    y=(proxy-in_sample.astype(float)*expense/1e4)[select]
                    record=performance(y)
                    for key in ("total_pct","cagr_pct","max_dd_pct","sharpe"):
                        row[f"proxy_{expense}bp_{key}"]=record[key]
                windows.append(row)
            paired=monthly(dates,target,cal.full,intraday,select)
            diff=paired.diff_bp/1e4
            count=dates[select].to_period("M").nunique()
            means.append(dict(symbol=name,sample=period,months=count,retained=len(diff),
                              rejected=count-len(diff),mean_turn_bp=paired.turn_bp.mean(),
                              mean_other_bp=paired.other_bp.mean(),mean_diff_bp=diff.mean()*1e4,
                              positive_months=(diff>0).sum(),**circular(diff,block=3)))
            if period=="long":
                records.append(paired.assign(symbol=name))
    for file,df in (("long_history",pd.DataFrame(windows)),("monthly",pd.concat(records)),
                    ("monthly_summary",pd.DataFrame(means))):
        df.to_csv(root/(file+".csv"),index=False,float_format="%.10g")


def archived(book,folder: Path):
    # Reuse the already loaded 61 months. No repeated large reads needed.
    first,last="2015-01-02","2019-12-31"
    dates=book.cal.dates
    present=(dates>=first)&(dates<=last)
    mask=turn(dates)
    expected=sessions(first,last)
    if not expected.dates.equals(dates[present]):
        raise ValueError("Incomplete archive")
    cal,bars,_=spy_history()
    alt=MinuteBook(cal,bars)
    flags=turn(cal.dates)
    ref=[o for o in orders(alt,"A","SPY") if flags[o.day]]
    base=replay(alt,ref,first,last)
    output,years,ledgers=[],[],[]
    for name in (*FUNDS,"A.SPY"):
        if name=="A.SPY":
            run=base
            inputs=alt,ref
        else:
            pool=[o for o in orders(book,"A",name) if mask[o.day]]
            inputs=book,pool
            run=replay(*inputs,first,last)
        m=summarize(run)
        m.update(concentration(run))
        m.update(circular(run.daily.ret))
        for sc in ALL[1:]:
            m[sc.name+"_pct"]=100*compounds(replay(*inputs,first,last,sc).daily.ret)
        output.append(dict(source=name,**m))
        for yr,g in run.daily.groupby(run.daily.index.year):
            years.append(dict(source=name,year=yr,active=g.fills.sum(),**performance(g.ret)))
        ledgers.append(run.daily[["orders","fills","exposure","ret"]].reset_index().assign(source=name))
    summary=pd.DataFrame(output)
    use=summary.source.isin(FUNDS)
    summary.loc[use,"holm_3_p"]=holm(summary.loc[use,"p"])
    for key,df in (("summary",summary),("years",pd.DataFrame(years)),("daily",pd.concat(ledgers))):
        df.to_csv(folder/("cycle_"+key+".csv"),index=False,float_format="%.12g" if key=="daily" else "%.9g")


if __name__=="__main__":
    history()
