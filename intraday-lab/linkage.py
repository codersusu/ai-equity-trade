"""Non-overlapping US moves vs. the *subsequent* local open-to-close return.

An auction-priced diagnostic. Results are provisional on any unresolved
signal dates and do not estimate realizable execution at the opening print.
"""
from argparse import ArgumentParser
import csv
from pathlib import Path
import exchange_calendars as xc
import numpy as np
import pandas as pd

from account import Ledger
from market import RAW, OUT, CACHE, spy_history, valid_ohlc, yahoo
from sources import fetch, verify
from stats import (circular, compounds, concentration, holm, performance, summarize)
from world import MARKETS

NAMES = ("1321.T", "2800.HK", "STW.AX", "ISF.L", "EXS1.DE")
STAGES = [("development","2010-01-01","2014-12-31"),
          ("validation","2015-01-01","2019-12-31"),
          ("holdout","2020-01-01","2026-03-31")]
MINUTE = pd.Timedelta(minutes=1)
PERIOD = pd.Timedelta(hours=96)


def alignment(venue, us, first, last):
    """Match using UTC. Reject dates when the candidate foreign move is stale."""
    other = xc.get_calendar(venue, start="2008-01-01", end="2026-12-31")
    source = xc.get_calendar("XNYS", start="2006-01-01", end="2027-01-31")
    grid = other.schedule[["open","close"]].copy()
    grid["previous"] = grid.close.shift()
    grid = grid.loc[first:last].copy()
    ok = ~grid.index.isin(other.early_closes.union(other.late_opens))
    states = source.schedule.loc[us.dates]
    loc = states.close.searchsorted(grid.open-pd.Timedelta(hours=1), side="right")-1
    if (loc<0).any():
        raise ValueError("No previous US session")
    ends = pd.DatetimeIndex(states.close.iloc[loc])
    starts = pd.DatetimeIndex(states.open.iloc[loc])
    lag = pd.DatetimeIndex(grid.open)-ends
    after = pd.DatetimeIndex(grid.previous)+15*MINUTE
    offset = np.maximum(1,np.ceil((after-starts)/MINUTE).astype(int))
    allowed = ok & us.full[loc] & (lag<=PERIOD) & (offset<=384)
    if not ((lag>=60*MINUTE).all() and (offset[allowed]>=1).all()):
        raise ValueError("Invalid clock ordering")
    if len(set(loc[allowed]))!=int(allowed.sum()):
        raise ValueError("Reused US information")
    grid["local_full"] = ok
    grid["allowed"] = allowed
    grid["us_day"] = us.dates[loc]
    grid["us_index"] = loc
    grid["minutes_after_ny_open"] = np.where(allowed,offset,-1)
    grid["lead_minutes"] = (lag/MINUTE).astype(int)
    return grid


def frame(symbol, us, b, last):
    venue = MARKETS[symbol][0]
    clock = alignment(venue,us,STAGES[0][1],last)
    valid = clock.allowed.values
    i = clock.us_index.values[valid]
    offset = clock.minutes_after_ny_open.values[valid]
    shock = np.full(len(clock),np.nan)
    shock[valid] = b.close[i,384]/b.open[i,offset]-1
    clock["shock"] = shock
    bars = yahoo(RAW/f"{symbol}_1d.json")
    local = bars.reindex(clock.index)
    clock["valid"] = valid_ohlc(local)
    clock["price_ok"] = valid_ohlc(local,False)
    clock["dayret"] = local.close/local.open-1
    pair = (local.dividend.eq(0)&local.split.eq(1)&clock.valid&
            clock.valid.shift(fill_value=False))
    clock["gap"] = (local.open/local.close.shift()-1).where(pair)
    return clock


def simulate(symbol, side, data, mode="base"):
    if side not in ("U","D"):
        raise ValueError("Unknown direction")
    orders = (data.shock>=.01) if side=="U" else (data.shock<=-.01)
    price_valid = data.price_ok if mode=="price_only" else data.valid
    unknown = orders & ~price_valid
    expense = MARKETS[symbol][-1] * {"free":0.,"stress":2.}.get(mode,1.)
    gross = data.dayret.where(orders & price_valid,0.)
    if mode=="outage_5pct":
        gross.loc[unknown] = -.05
    r = gross-orders.astype(int)*(expense/1e4)
    d = pd.DataFrame(dict(ret=r,orders=orders.astype(int),fills=orders.astype(int),
                          exposure=orders.astype(int))).rename_axis("date")
    # These are modelled instructions, not observed fills. Even an unknown
    # execution gets a full cost charge and remains in the return series.
    t = pd.DataFrame(dict(date=data.index[orders],symbol=symbol,
                          gross_bp=gross.where(~unknown)[orders].values*1e4,
                          net_bp=r[orders].values*1e4,contribution=r[orders].values,
                          outage=unknown[orders].values.astype(int)))
    return Ledger(d,t,pd.DataFrame())


def describe(name,symbol,stage,side,data):
    r = simulate(symbol,side,data)
    result = summarize(r)
    result.update(rule=name,stage=stage,cost_bp=MARKETS[symbol][-1],
                  first=data.index[0],last=data.index[-1],unpaired_us=int(data.shock.isna().sum()))
    result["known"] = result["trades"]-result["unresolved"]
    chosen = r.daily.orders.astype(bool)
    gap = data.gap[chosen].dropna()
    all_ok = data.shock.notna() & data.valid
    result.update(gap_observations=len(gap),mean_gap_bp=gap.mean()*1e4,
                  all_day_bp=data.loc[all_ok,"dayret"].mean()*1e4)
    return r,result


def run(preliminary):
    out = CACHE/"preliminary"/"linkage" if preliminary else OUT/"linkage"
    out.mkdir(exist_ok=True,parents=True)
    periods = STAGES[:2] if preliminary else STAGES
    us,bars,_ = spy_history()
    rows,summary,series,years,clocks = [],[],[],[],[]
    for symbol in NAMES:
        history = frame(symbol,us,bars["SPY"],periods[-1][-1])
        for stage,first,last in periods:
            d = history.loc[first:last]
            for side in "UD":
                name=f"L.{side}.{symbol}"
                path,result = describe(name,symbol,stage,side,d)
                rows.append(result.copy())
                for yr,subset in path.daily.groupby(path.daily.index.year):
                    years.append(dict(rule=name,year=yr,stage=stage,
                                      signals=int(subset.orders.sum()),**performance(subset.ret)))
                if stage!="holdout":
                    continue
                z=path.daily.copy()
                z["unresolved"] = (z.orders.gt(0) & ~d.valid).astype(int)
                series.append(z[["ret","orders","unresolved"]].reset_index().assign(rule=name))
                result.update(concentration(path))
                for tag in ("free","stress","outage_5pct","price_only"):
                    alt=simulate(symbol,side,d,tag)
                    result[tag+"_pct"]=100*compounds(alt.daily.ret)
                for k in (5,20,60):
                    bounds=circular(path.daily.ret,k)
                    result.update({a+(f"_{k}" if k!=20 else ""):v for a,v in bounds.items()})
                summary.append(result)
            visible = d.shock.notna()
            used = d.shock.abs().ge(.01)
            clocks.append(dict(symbol=symbol,stage=stage,days=len(d),normal=d.local_full.sum(),
                               matched=d.allowed.sum(),observed=visible.sum(),large=used.sum(),
                               bad_local=(~d.valid).sum(),unknown=(used&~d.valid).sum(),
                               first_minute=d.loc[visible,"minutes_after_ny_open"].min(),
                               last_start=d.loc[visible,"minutes_after_ny_open"].max(),
                               min_lead=d.loc[visible,"lead_minutes"].min(),
                               max_lead=d.loc[visible,"lead_minutes"].max()))
            if stage=="holdout":
                take=["us_day","minutes_after_ny_open","lead_minutes","valid"]
                diag=d.loc[used,take].copy()
                diag["direction"]=np.where(d.loc[used,"shock"]>0,"U","D")
                diag.to_csv(out/f"clock_{symbol}.csv",index_label="local_day")
    for record,stem in ((rows,"periods"),(years,"years"),(clocks,"alignment")):
        pd.DataFrame(record).to_csv(out/f"{stem}.csv",index=False,float_format="%.8g")
    if not preliminary:
        s=pd.DataFrame(summary)
        if len(s)!=10 or not s.rule.is_unique:
            raise ValueError("Expected 10 spillover diagnostics")
        s["holm_10_p"]=holm(s.p)
        s.to_csv(out/"summary.csv",index=False,float_format="%.8g")
        pd.concat(series).to_csv(out/"daily.csv",index=False,float_format="%.12g")
    print("International evidence:",out)


def acquire(offline):
    RAW.mkdir(exist_ok=True,parents=True)
    with Path("linkage_inputs.csv").open() as f:
        for row in csv.DictReader(f):
            fetch(row,offline)


if __name__=="__main__":
    cli=ArgumentParser(description=__doc__)
    cli.add_argument("--offline",action="store_true")
    cli.add_argument("--preliminary",action="store_true")
    args=cli.parse_args()
    verify(args.offline,["spy"])
    acquire(args.offline)
    run(args.preliminary)
