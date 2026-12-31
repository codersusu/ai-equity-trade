"""Intraday quote/print diagnostics on two free sample files.

Kibot describes these as whole-second, mainly round-lot trades with a
contemporaneous NBBO. Quotes are sampled at trades, not continuously.
The symbols/dates are deliberately separate from the strategy files.
"""
import argparse
import csv
from pathlib import Path
import numpy as np
import pandas as pd

from execution_data import read_files, summarize
from market import OUT, RAW, sessions
from sources import fetch, verify

NAMES={"IVE":20000,"WDC":5000}
PERIOD=("2026-11-30","2026-12-29")
WINDOWS=[("09:30-09:35",0,5),("09:35-10:30",5,60),("10:30-15:30",60,360),
         ("15:30-16:00",360,390),("all",0,390)]
SLOTS={"09:35:15":315,"09:46":960,"10:30:15":3615,"15:31":21660,
       "15:55":23100,"15:55:15":23115}
PAIRS=[("09:35:15","15:55:15"),("09:46","15:55"),
       ("10:30:15","15:55:15"),("15:31","15:55")]
SAVE=OUT/"quotes"


def load(symbol):
    cal=sessions(*PERIOD)
    a=pd.read_csv(RAW/(symbol+"_ticks.csv"),header=None,
                  names=["day","clock","trade","bid","ask","size"])
    t=pd.to_datetime(a.day+" "+a.clock,format="%m/%d/%Y %H:%M:%S")
    if not t.is_monotonic_increasing or t.isna().any():
        raise ValueError(f"{symbol} non-chronological data")
    days=t.dt.normalize()
    i=cal.dates.get_indexer(days)
    if (i<0).any() or set(days)!=set(cal.dates):
        raise ValueError(f"{symbol} dates")
    q=a[["trade","bid","ask","size"]].values
    if not (np.isfinite(q)&(q>0)).all():
        raise ValueError(f"{symbol} prices")
    a["date"]=days
    a["second"]=(t-days).dt.total_seconds().astype(int)-34200
    a["minute"]=a.second//60
    if not a.minute.between(0,389).all():
        raise ValueError(f"{symbol} outside regular session")
    a["mid"]=(a.bid+a.ask)/2.
    a["spread_bp"]=(a.ask-a.bid)/a.mid*10000
    a["outside"]=(a.trade<a.bid)|(a.trade>a.ask)
    # Multiple identical prints in one second may be separate trades.
    # No deduplication. Never use a crossed quote as a plausible fill.
    return a.loc[cal.full[i]],dict(symbol=symbol,all_rows=len(a),short_rows=int((~cal.full[i]).sum()),
                                  dates=len(cal.dates),full=int(cal.full.sum()))


def measures(symbol,ticks):
    rows=[]
    for label,lo,hi in WINDOWS:
        part=ticks[ticks.minute.between(lo,hi-1)]
        clean=part.loc[part.ask>=part.bid]
        sampled=clean.drop_duplicates(["date","minute"],keep="first")
        potential=ticks.date.nunique()*(hi-lo)
        rows.append(dict(symbol=symbol,window=label,prints=len(part),usable=len(clean),
                         crossed=len(part)-len(clean),locked=int((clean.ask==clean.bid).sum()),
                         outside_pct=100*clean.outside.mean(),
                         seconds=clean[["date","second"]].drop_duplicates().shape[0],
                         expected_minutes=potential,observed_minutes=len(sampled),
                         median_by_print_bp=clean.spread_bp.median(),
                         p95_by_print_bp=clean.spread_bp.quantile(.95),
                         mean_by_share_bp=np.average(clean.spread_bp,weights=clean["size"]),
                         first_print_median_bp=sampled.spread_bp.median(),
                         first_print_p95_bp=sampled.spread_bp.quantile(.95)))
    return rows


def observed(one):
    # The first eligible print at or after the second. File order breaks ties.
    sample=one[one.ask>=one.bid]
    ticks=sample.second.to_numpy()
    return {key:sample.iloc[j] for key,second in SLOTS.items()
            if (j:=np.searchsorted(ticks,second))<len(ticks)}


def estimate(symbol,ticks):
    clock,pairs=[],[]
    for day,one in ticks.groupby("date",sort=True):
        observed_at=observed(one)
        for key,z in observed_at.items():
            delay=z.second-SLOTS[key]
            clock.append(dict(symbol=symbol,date=day,slot=key,wait_s=delay,
                              spread_bp=z.spread_bp,outside=int(z.outside),locked=int(z.bid==z.ask)))
        for first,last in PAIRS:
            if first not in observed_at or last not in observed_at:
                continue
            x,y=observed_at[first],observed_at[last]
            if x.second>=y.second:
                continue
            mid_to_cross=((x.ask-x.mid)/x.mid+(y.mid-y.bid)/y.mid)*10000
            print_to_cross=((x.ask-x.trade)/x.trade+(y.trade-y.bid)/y.trade)*10000
            pairs.append(dict(symbol=symbol,date=day,first=first,last=last,
                       buy_wait_s=x.second-SLOTS[first],sell_wait_s=y.second-SLOTS[last],
                       inside_both=not(x.outside or y.outside),
                       two_half_spreads_bp=mid_to_cross,print_to_cross_bp=print_to_cross))
    return clock,pairs


def report(clock,pairs,full):
    summary,fees=[],[]
    for (s,key),group in clock.groupby(["symbol","slot"]):
        summary.append(dict(symbol=s,slot=key,expected=full,observed=len(group),
                            within12=(group.wait_s<=12).sum(),median_wait_s=group.wait_s.median(),
                            max_wait_s=group.wait_s.max(),median_spread_bp=group.spread_bp.median(),
                            p95_spread_bp=group.spread_bp.quantile(.95)))
    for (s,first,last),g in pairs.groupby(["symbol","first","last"]):
        ok=(g.buy_wait_s<=12)&(g.sell_wait_s<=12)
        fees.append(dict(symbol=s,first=first,last=last,expected=full,observed=len(g),
                         within12_both=ok.sum(),inside_both=g.inside_both.sum(),
                         median_half_spreads_bp=g.two_half_spreads_bp.median(),
                         p95_half_spreads_bp=g.two_half_spreads_bp.quantile(.95),
                         median_print_to_cross_bp=g.print_to_cross_bp.median(),
                         p95_print_to_cross_bp=g.print_to_cross_bp.quantile(.95),
                         within12_median_bp=g.loc[ok,"two_half_spreads_bp"].median()))
    return pd.DataFrame(summary),pd.DataFrame(fees)


def run(offline=False,verified=False):
    if not verified:
        verify(offline,["costs"])
    with Path("quote_inputs.csv").open() as f:
        for field in csv.DictReader(f):
            fetch(field,offline)
    coverage,windows,clock,pairs,venues=[],[],[],[],[]
    data=read_files(list(NAMES))
    for s,qty in NAMES.items():
        ticks,facts=load(s)
        coverage.append(facts)
        windows.extend(measures(s,ticks))
        times,costs=estimate(s,ticks)
        clock.extend(times)
        pairs.extend(costs)
        market=data[data.Symbol.eq(s)&data.OrderSize.eq(qty)&data.type.eq("market")]
        if len(set(market.RptDate))!=3:
            raise ValueError(f"Rule 605 coverage for {s}")
        venues.append(dict(symbol=s,size_floor=qty,**summarize(market).to_dict()))
    if len(set(z["full"] for z in coverage))!=1:
        raise ValueError("Inconsistent calendars")
    df_clock,df_pairs=pd.DataFrame(clock),pd.DataFrame(pairs)
    timing,spread=report(df_clock,df_pairs,coverage[0]["full"])
    SAVE.mkdir(exist_ok=True,parents=True)
    for name,rows in [("coverage",coverage),("windows",windows),("clock",df_clock),("paired",df_pairs),
                      ("wait",timing),("cost",spread),("rule_605",venues)]:
        pd.DataFrame(rows).to_csv(SAVE/(name+".csv"),index=False,float_format="%.10g",
                                  date_format="%Y-%m-%d")
    print("Quote checks saved to",SAVE)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--offline",action="store_true")
    cli.add_argument("--verified",action="store_true",help="skip rehash of primary 605 inputs")
    run(**vars(cli.parse_args()))
