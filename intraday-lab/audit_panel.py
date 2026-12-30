"""Independent C.X check using a streaming raw reader and Decimal ledger.

Uses only the Python standard library plus pyarrow to decode Parquet. No
research signal, calendar, replay, statistical or normalized data imports.
Run from intraday-lab after checking the two pinned panel files.
"""
from collections import defaultdict, deque
from csv import DictReader
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from functools import lru_cache
from math import isclose, isfinite
from statistics import median
from zoneinfo import ZoneInfo
import pyarrow as pa
import pyarrow.parquet as pq

from crossaudit import require,side

NY=ZoneInfo("America/New_York")
START=date(2025,12,1)
END=date(2026,9,28)
OFF=set(("2025-12-24 2025-12-25 2026-01-01 2026-01-19 2026-02-16 2026-04-03 "
         "2026-05-25 2026-06-19 2026-07-03 2026-09-07").split())


def dates():
    # Dec 24 is a short day. Remaining dates in 2026 here are all full
    # sessions and do not include Columbus Day or Veterans Day.
    calendar=[]
    day=START
    while day<=END:
        if day.weekday()<5 and day.isoformat() not in OFF:
            calendar.append(day.isoformat())
        day+=timedelta(days=1)
    return calendar


@lru_cache(None)
def slot(epoch):
    local=datetime.fromtimestamp(epoch/1e9,tz=NY)
    require(local.second==local.microsecond==0,epoch)
    return local.date().isoformat(),60*(local.hour-9)+local.minute-30


def data(symbols):
    # Timestamps are explicit UTC nanoseconds. Host timezone is irrelevant.
    lower=int(datetime(2025,12,1,tzinfo=timezone.utc).timestamp()*1e9)
    columns=["timestamp","symbol","open","high","low","close","volume"]
    history=defaultdict(dict)
    for num in (0,1):
        p=pq.ParquetFile(f".cache/raw/twenty{num}.parquet")
        require(p.schema_arrow.field("timestamp").type==pa.timestamp("ns",tz="UTC"),num)
        for block in p.iter_batches(batch_size=65536,columns=columns):
            time=block.column(0).cast(pa.int64()).to_pylist()
            if max(time)<lower:
                continue
            fields=[block.column(j).to_pylist() for j in range(1,len(columns))]
            for epoch,s,o,h,l,c,v in zip(time,*fields):
                if epoch<lower or s not in symbols:
                    continue
                d,m=slot(epoch)
                if not (0<=m<=14 or m==16 or 385<=m<390):
                    continue
                require(min(o,l,c,h,v)>0 and h>=max(o,c) and l<=min(o,c) and
                        isfinite(o+c+v+l+h),s,d,m,"inspect invalid input")
                one=history[d,s]
                require(m not in one,s,d,m,"inspect duplicate")
                one[m]=(D(str(o)),D(str(h)),D(str(c)),D(str(v)))
    return history


def today(b,prior):
    bars=[b[i] for i in range(15) if i in b]
    money=None
    before=[a for a in prior if a is not None]
    if len(bars)>=12 and all(i in b for i in range(5)):
        money=sum(c*v for _,_,c,v in bars)
    # Strictly chronological history. Append the current day only after
    # copying the prior window. A missing day consumes one observation.
    prior.append(money)
    if money is None or len(before)<16 or 14 not in b:
        return None
    ratio=money/median(before)
    price=b[14][2]
    cap=int(sum(b[i][3] for i in range(10,15) if i in b)/100)
    if (b[4][2]>b[0][0] and price>max(b[i][1] for i in range(5)) and
            price>=10 and ratio>=2 and cap>=1):
        return ratio,price,cap
    return None


def audit():
    with open("stocks.csv",encoding="utf-8") as f:
        names=sorted(z["symbol"] for z in DictReader(f))
    require(len(names)==len(set(names))==65,"stock universe")
    with open("results/daily.csv",encoding="utf-8") as f:
        days={z["date"]:z for z in DictReader(f) if z["rule"]=="C.X"}
    with open("results/orders.csv",encoding="utf-8") as f:
        ledger={(z["date"],z["symbol"]):z for z in DictReader(f) if z["rule"]=="C.X"}
    raw=data(set(names))
    last={s:deque(maxlen=20) for s in names}
    capital=D(30000)
    count=0
    for d in dates():
        choices=[]
        for s in names:
            a=today(raw[d,s],last[s])
            if a:
                ratio,price,cap=a
                choices.append((-ratio,s,price,cap))
        if d<"2026":
            continue
        selected=sorted(choices)[:3]
        expected=days.pop(d)
        require(len(selected)==int(expected["orders"]),d,"signal count")
        change=D(0)
        for _,ticker,price,cap in selected:
            record=ledger.pop((d,ticker))
            b=raw[d,ticker]
            q=min(cap,int(capital*D(".3")/price))
            end=next(i for i in range(385,390) if i in b)
            require((q,960,end*60)==(int(record["qty"]),int(record["entry_sec"]),
                                     int(record["exit_sec"])),d,ticker,"execution")
            entry,exit_=b[16][0],b[end][0]
            buy=side(q*entry*D("1.0004"),q,False)
            sell=side(q*exit_*D(".9996"),q,True)
            require(0<buy<=capital/3,d,ticker,"budget")
            profit=sell-buy
            for key,number in [("gross_bp",(exit_/entry-1)*10000),
                               ("net_bp",profit/(entry*q)*10000),("contribution",profit/capital)]:
                require(isclose(float(record[key]),float(number),abs_tol=1e-10,rel_tol=1e-10),
                        d,ticker,key,number,record[key])
            change+=profit
            count+=1
        require(isclose(float(change/capital),float(expected["ret"]),abs_tol=1e-11),d)
        capital+=change
    require(not days and not ledger and count==169,"unmatched",count)
    print("C.X: 185 sessions and",count,"round trips match from raw data. Final USD",round(capital,6))


if __name__=="__main__":
    audit()
