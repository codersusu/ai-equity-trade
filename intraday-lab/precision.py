"""Descriptive uncertainty in growth, with the original 3% hurdle fixed.

Uses the already published daily accounts. No strategy code, raw data or
parameter selection. The upper endpoints describe resampling uncertainty
conditional on these histories, not worst cases or limits on future growth.
"""
from pathlib import Path
import math

import numpy as np
import pandas as pd

SEED = 20261230
REPLICATIONS = 200_000
ALPHA = .05/34
TARGET = 3.
LENGTHS = (5,20,60)
BASE = Path("results")


def means(x,block,reps=REPLICATIONS):
    """Circular resampling of daily log returns, trimming the last block."""
    n=len(x)
    if n<block or block<=0 or not np.isfinite(x).all():
        raise ValueError("Invalid history")
    rng=np.random.default_rng([SEED,n,block])
    parts=(n+block-1)//block
    last=n-block*(parts-1)
    extended=np.concatenate([x,x[:block-1]])
    prefix=np.empty(len(extended)+1)
    prefix[0]=0.
    np.cumsum(extended,out=prefix[1:])
    full=prefix[block:]-prefix[:-block]
    tail=prefix[last:last+n]-prefix[:n]
    draws=np.empty(reps)
    for i in range(0,reps,1024):
        count=min(1024,reps-i)
        starts=rng.integers(0,n,(count,parts))
        draws[i:i+count]=(full[starts[:,:-1]].sum(axis=1)+tail[starts[:,-1]])/n
    return draws


def annual(g):
    return math.expm1(252*g)*100


def endpoints(x,block,reps=REPLICATIONS):
    sample=means(x,block,reps)
    q0,low,high,q1=np.quantile(sample,[ALPHA,.025,.975,1-ALPHA])
    mean=x.mean()
    percentile=annual(q1)
    basic=annual(2*mean-q0)
    return dict(block=block,days=len(x),replications=reps,alpha=ALPHA,
                cagr_pct=annual(mean),low_pct=annual(low),high_pct=annual(high),
                percentile_upper_pct=percentile,basic_upper_pct=basic,
                higher_upper_pct=max(percentile,basic))


def run():
    data=pd.read_csv(BASE/"daily.csv",usecols=["rule","date","ret"])
    data=data[data.rule.str.startswith(("A.","B."))]
    tables=[]
    output=[]
    for rule,g in data.groupby("rule",sort=True):
        if (len(g)!=(1569 if rule[0]=="A" else 747) or g.date.duplicated().any()
                or not g.date.is_monotonic_increasing or not (g.ret>-1).all()):
            raise ValueError(rule)
        x=np.log1p(g.ret.to_numpy())
        bounds=[endpoints(x,b) for b in LENGTHS]
        tables.extend(dict(rule=rule,**row) for row in bounds)
        main=bounds[1]
        largest=max(z["higher_upper_pct"] for z in bounds)
        output.append(dict(rule=rule,cagr_pct=main["cagr_pct"],low_20_pct=main["low_pct"],
                           high_20_pct=main["high_pct"],largest_upper_pct=largest,
                           target_pct=TARGET,all_six_below=largest<TARGET))
    if len(output)!=13:
        raise ValueError("Incomplete eligible family")
    root=BASE/"precision"
    root.mkdir(exist_ok=True,parents=True)
    for name,rows in [("bounds",tables),("summary",output)]:
        pd.DataFrame(rows).to_csv(root/(name+".csv"),index=False,float_format="%.11g")
    print("Descriptive growth bounds calculated. No promotion decisions changed.")


if __name__=="__main__":
    run()
