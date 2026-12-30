"""Recompute published block intervals and p values from derived daily returns.

Standalone NumPy implementation for validation, not the research estimator.
Build each resampled time index explicitly. No use of stats.py, signal code,
price history or account code. Allow for decimal CSV rounding.
"""
import argparse
from collections import defaultdict
import csv
from pathlib import Path
import numpy as np

BASE = Path(__file__).resolve().parent/"results"


def read(path):
    with (BASE/(path+".csv")).open(encoding="utf-8",newline="") as src:
        return list(csv.DictReader(src))


def cases(group):
    root=group+"/" if group else ""
    if group=="linkage":
        for z in read(root+"summary"):
            for block,suffix in [(5,"_5"),(20,""),(60,"_60")]:
                yield z["rule"],block,[float(z[k+suffix]) for k in ("low_bp","high_bp","p")]
    elif group=="world_cycle":
        for z in read(root+"summary"):
            yield z["symbol"],20,[float(z[k]) for k in ("low_bp","high_bp","p")]
    elif group=="cycle":
        for z in read(root+"summary"):
            yield z["rule"],20,[float(z[k]) for k in ("low_bp","high_bp","p")]
    elif group=="japan":
        for z in read(root+"summary"):
            if z["stage"]=="holdout" and z["scenario"]=="domestic":
                yield z["symbol"],20,[float(z[k]) for k in ("low_bp","high_bp","p")]
    else:
        for z in read(root+"uncertainty"):
            yield z["rule"],int(z["block"]),[float(z[k]) for k in ("low_bp","high_bp","p")]


def explicit(values,block):
    n=len(values)
    rng=np.random.default_rng([20261230,n,block])
    sample=np.empty(20000)
    for begin in range(0,len(sample),250):
        origins=rng.integers(0,n,(250,(n+block-1)//block))
        indices=(origins[:,:,None]+np.arange(block)).reshape(250,-1)[:,:n]%n
        sample[begin:begin+250]=values[indices].mean(axis=1)
    bounds=np.percentile(sample*1e4,[2.5,97.5])
    if np.ptp(values)<1e-14:
        return *bounds,1.
    exceed=np.count_nonzero(sample>=2*values.mean()-1e-15)
    return *bounds,(exceed+1)/20001


def run(group):
    paths=defaultdict(list)
    for z in read((group+"/" if group else "")+"daily"):
        paths[z.get("rule",z.get("symbol"))].append(float(z["ret"]))
    seen=set()
    err=np.zeros(3)
    for key,block,expected in cases(group):
        if (key,block) in seen:
            raise ValueError(f"Duplicate {key} {block}")
        seen.add((key,block))
        observed=explicit(np.array(paths[key]),block)
        diff=np.abs(np.subtract(observed,expected))
        err=np.maximum(err,diff)
        np.testing.assert_allclose(observed,expected,rtol=2e-7,atol=2e-7,
                                   err_msg=f"{key}, block {block}")
    count={"":34,"transfer":8,"linkage":10,"japan":3,"cycle":4,"world_cycle":9}[group]
    if len(paths)!=count or len(seen)!=count*(1 if group in ("japan","cycle","world_cycle") else 3):
        raise ValueError(f"Incomplete group {group}")
    print(group or "primary",len(seen),"resampling checks passed. Maximum absolute discrepancies",
          f"bounds {err[:2].max():.2g} bp, p {err[2]:.2g}",flush=True)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--transfer",action="store_true",help="also check the pre-2020 panel")
    args=cli.parse_args()
    for part in ["","linkage","japan","cycle","world_cycle"]+(["transfer"] if args.transfer else []):
        run(part)
