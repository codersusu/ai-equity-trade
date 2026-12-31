"""Reconstruct the 2015–19 transfers from raw monthly quotes and constituents.

Read-only. Run from the lab after checking archive_inputs.csv and the main
ETF daily files. Uses Arrow only to select and decode raw timestamps and
quotes. Signal and cash arithmetic use the separate Decimal implementations
in audit_panel and crossaudit. No import from the primary simulation.
"""
from bisect import bisect_right
from collections import defaultdict, deque
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from functools import lru_cache
import json
from math import isclose, isfinite
from pathlib import Path
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from audit_panel import morning, other_signal, today
from crossaudit import require, side

RAW = Path(".cache/raw")
OUT = Path("results/transfer")
NY = ZoneInfo("America/New_York")
FUNDS = ("IWM","QQQ","SPY")
CLOSED = set("""
2014-12-25
2015-01-01 2015-01-19 2015-02-16 2015-04-03 2015-05-25 2015-07-03 2015-09-07 2015-11-26 2015-12-25
2016-01-01 2016-01-18 2016-02-15 2016-03-25 2016-05-30 2016-07-04 2016-09-05 2016-11-24 2016-12-26
2017-01-02 2017-01-16 2017-02-20 2017-04-14 2017-05-29 2017-07-04 2017-09-04 2017-11-23 2017-12-25
2018-01-01 2018-01-15 2018-02-19 2018-03-30 2018-05-28 2018-07-04 2018-09-03 2018-11-22 2018-12-05 2018-12-25
2019-01-01 2019-01-21 2019-02-18 2019-04-19 2019-05-27 2019-07-04 2019-09-02 2019-11-28 2019-12-25
""".split())
SHORT = set("""
2014-12-24 2015-11-27 2015-12-24 2016-11-25 2017-07-03 2017-11-24
2018-07-03 2018-11-23 2018-12-24 2019-07-03 2019-11-29 2019-12-24
""".split())
BANK = set("""
2015-10-12 2015-11-11 2016-10-10 2016-11-11 2017-10-09 2018-10-08 2018-11-12 2019-10-14 2019-11-11
""".split())
STOCK = {"T.X":(16,385),"T.Y":(31,60),"T.Z":(361,385)}


def rows(path):
    with path.open(encoding="utf-8",newline="") as stream:
        return list(csv.DictReader(stream))


def sessions():
    result = defaultdict(list)
    d = date(2014,12,1)
    while d.year <= 2019:
        key = d.isoformat()
        if d.weekday() < 5 and key not in CLOSED:
            result[key[:7]].append(key)
        d += timedelta(days=1)
    return result


def members(days):
    changes = {r["date"]:set(r["tickers"].split(",")) for r in rows(RAW/"sp500-changes.csv")}
    checkpoints = sorted(changes)
    spans = [(r["start_date"],r["end_date"] or "9999",r["ticker"])
             for r in rows(RAW/"sp500-intervals.csv")]
    result = {}
    for d in days:
        i = bisect_right(checkpoints,d)-1
        require(i >= 0,d)
        result[d] = changes[checkpoints[i]]
        eligible = [s for left,right,s in spans if left <= d < right]
        require(result[d] == set(eligible) and len(eligible)==len(result[d]),d,"constituents")
    return result


def anchor(symbol):
    data = json.loads((RAW/f"{symbol}_1d.json").read_bytes())["chart"]["result"][0]
    def local(t):
        return datetime.fromtimestamp(t,NY).date().isoformat()
    dividends = defaultdict(D)
    for r in data["events"]["dividends"].values():
        dividends[local(r["date"])] += D(str(r["amount"]))
    require(not any("2014-12"<=local(x["date"])<"2020"
                    for x in data["events"].get("splits",{}).values()),symbol)
    dates = [local(t) for t in data["timestamp"]]
    price = data["indicators"]["quote"][0]["close"]
    return {d:D(str(round(price[i-1],8)))-dividends[d]
            for i,d in enumerate(dates) if i and "2015"<=d<"2020"}


@lru_cache(maxsize=131072)
def amount(x):
    return D(str(x))


def raw_month(month,days,index):
    # Derive UTC keys directly from an independent local exchange calendar.
    # Abort if a sale needs a bar beyond the selected continuous slices.
    slots = [*range(30),31,*range(59,76),*range(355,362),*range(385,390)]
    clock = {}
    for d in days:
        if d not in SHORT:
            epoch = int(datetime.fromisoformat(d+"T09:30").replace(tzinfo=NY).timestamp())
            for m in slots:
                clock[(epoch+60*m)*10**9] = (d,m)
    times = pa.array(list(clock),type=pa.int64())
    ids = pa.array(sorted(set(FUNDS).union(*(index[d] for d in days))))
    stream = pq.ParquetFile(RAW/f"finn-{month}.parquet")
    require(stream.schema_arrow.field("timestamp").type==pa.timestamp("ns",tz="UTC"),month)
    series = defaultdict(dict)
    lows = defaultdict(dict)
    columns = ["timestamp","ticker","open","high","low","close","volume"]
    for part in stream.iter_batches(batch_size=262144,columns=columns):
        sample = part.filter(pc.is_in(part.column(0).cast(pa.int64()),value_set=times))
        sample = sample.filter(pc.is_in(sample.column(1),value_set=ids))
        t = sample.column(0).cast(pa.int64()).to_pylist()
        fields = [sample.column(j).to_pylist() for j in range(1,len(columns))]
        for stamp,s,o,h,low,c,v in zip(t,*fields,strict=True):
            d,m = clock[stamp]
            if s not in FUNDS and s not in index[d]:
                continue
            b = series[d,s]
            require(m not in b and isfinite(o+c+low+h+v) and 0<low<=min(o,c)
                    and h>=max(o,c) and v>0,d,s,m,"inspect quote")
            b[m] = amount(o),amount(h),amount(c),amount(v)
            if s in FUNDS:
                lows[d,s][m] = amount(low)
    return series,lows


def etf_orders(d,tape,lows,prev,turn):
    funds = {s:tape[d,s] for s in FUNDS}
    if turn:
        for s,b in funds.items():
            if 3 in b:
                yield s,s,5,385,b[3][2],None
    if all(0 in b and 59 in b for b in funds.values()):
        moves = {s:b[59][2]/b[0][2] for s,b in funds.items()}
        if min(moves.values())>1:
            name = max(moves,key=moves.get)
            yield "T.S",name,61,386,funds[name][59][2],None
    for s in ("QQQ","IWM"):
        b = funds[s]
        if 359 not in b or not all(i in b for i in range(30)):
            continue
        spread = max(b[i][1] for i in range(30))-min(lows[d,s][i] for i in range(30))
        if spread*100 >= b[0][0]:
            for tag,m in (("G",29),("H",359)):
                if b[m][2]>prev[s][d]:
                    yield "T."+tag+"."+s,s,361,385,b[359][2],None


def stock_orders(d,tape,active,past_x,past_z):
    choices = defaultdict(list)
    market = morning(tape[d,"SPY"])
    for s in past_x:
        if s not in active:
            past_x[s].append(None)
            past_z[s].append(None)
            continue
        b = tape[d,s]
        for tag,signal in [("T.X",today(b,past_x[s])),
                           ("T.Y",other_signal(b,"C.Y",market,None)),
                           ("T.Z",other_signal(b,"C.Z",market,past_z[s]))]:
            if signal:
                rank,price,cap = signal
                choices[tag].append((-rank,s,price,cap))
    for tag in STOCK:
        for _,s,price,cap in sorted(choices[tag])[:3]:
            yield tag,s,*STOCK[tag],price,cap


class Account:
    def __init__(self,name,expected,filled,missed):
        self.name = name
        self.days = {r["date"]:r for r in expected}
        self.done = {(r["date"],r["symbol"]):r for r in filled}
        self.missed = {(r["date"],r["symbol"]):r for r in missed}
        require(len(self.days)==len(expected)==1258 and len(self.done)==len(filled)
                and len(self.missed)==len(missed),name,"duplicate or missing ledger")
        self.nav = self.cash = D(30000)
        self.locked = D(0)
        self.trades = self.rejects = 0

    def audit(self,d,tape,orders):
        name = self.name
        daily = self.days.pop(d)
        if d not in BANK:
            self.cash += self.locked
            self.locked = D(0)
        avail = self.cash/(3 if name in STOCK else 1)
        shift = D(".0004") if name in STOCK else D(".0001")
        delta = exposure = D(0)
        bought = 0
        require(int(daily["orders"])==len(orders),name,d,"instructions",orders,daily)
        for ticker,entry,sale,ref,cap in orders:
            b = tape[d,ticker]
            q = int(avail*D(".9")/ref)
            if cap is not None:
                q = min(cap,q)
            if not q or entry not in b:
                reason = "cash_or_size" if not q else "missing_entry"
                skip = self.missed.pop((d,ticker))
                require(skip["reason"]==reason and int(skip["entry_min"])==entry,name,d,ticker)
                self.rejects += 1
                continue
            end = next((i for i in range(sale,76 if sale==60 else 390) if i in b),None)
            require(end is not None,name,d,ticker,"inspect missing exit")
            first,last = b[entry][0],b[end][0]
            debit = side(first*q*(1+shift),q,False)
            credit = side(last*q*(1-shift),q,True)
            require(0<debit<=avail,name,d,ticker,"buying power")
            profit = credit-debit
            if name not in FUNDS:
                transaction = self.done.pop((d,ticker))
                require((q,entry-1,entry*60,end*60,0)==tuple(int(transaction[k]) for k in (
                        "qty","decision_min","entry_sec","exit_sec","outage")),name,d,ticker,transaction)
                for k,v in [("gross_bp",(last/first-1)*10000),("net_bp",profit/(q*first)*10000),
                            ("contribution",profit/self.nav)]:
                    require(isclose(float(v),float(transaction[k]),abs_tol=1e-10,rel_tol=1e-10),
                            name,d,ticker,k,v,transaction[k])
            self.cash -= debit
            self.locked += credit
            delta += profit
            exposure += first*q
            bought += 1
        require(self.cash>=0 and int(daily["fills"])==bought,name,d,"budget or fills")
        for key,z in [("ret",delta/self.nav),("exposure",exposure/self.nav)]:
            require(isclose(float(z),float(daily[key]),abs_tol=1e-11,rel_tol=1e-10),
                    name,d,key,z,daily[key])
        self.trades += bought
        self.nav += delta
        require(self.nav==self.cash+self.locked,name,d,"cash")

    def finish(self):
        require(not self.days and not self.done and not self.missed,self.name,"unmatched")
        print(self.name,self.trades,"matched round trips,",self.rejects,"not filled. Final USD",
              round(self.nav,6))


def main():
    calendar = sessions()
    index = members([d for group in calendar.values() for d in group])
    names = sorted(set.union(*index.values()))
    require(len(names)==660 and not set(names).intersection(FUNDS),"universe")
    past_x = {s:deque(maxlen=20) for s in names}
    past_z = {s:deque(maxlen=20) for s in names}
    prev = {s:anchor(s) for s in ("QQQ","IWM")}
    day,filled,missed,turn = [rows(OUT/(k+".csv")) for k in ("daily","orders","missed","cycle_daily")]
    accounts = {}
    for rule in sorted({r["rule"] for r in day}):
        accounts[rule] = Account(rule,*[[r for r in frame if r["rule"]==rule]
                                        for frame in (day,filled,missed)])
    require(len(accounts)==8,"transfer count")
    for s in FUNDS:
        accounts[s] = Account(s,[r for r in turn if r["source"]==s],[],[])
    for month,days in calendar.items():
        tape,lows = raw_month(month,days,index)
        for d in days:
            instructions = defaultdict(list)
            if d not in SHORT:
                for rule,*params in stock_orders(d,tape,index[d],past_x,past_z):
                    instructions[rule].append(params)
                if d[:4]=="2014":
                    continue
                for rule,*params in etf_orders(d,tape,lows,prev,d in days[:3] or d==days[-1]):
                    instructions[rule].append(params)
            if d[:4]!="2014":
                for name,account in accounts.items():
                    account.audit(d,tape,instructions[name])
        del tape,lows
        print(month,"checked",flush=True)
    for account in accounts.values():
        account.finish()


if __name__=="__main__":
    main()
