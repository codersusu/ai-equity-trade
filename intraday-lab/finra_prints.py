"""Post-hoc price/time check using only public FINRA/NYSE TRF short-sale prints.

Input is the frozen order list. This program never places, modifies or filters
an order. A match means there was a reported transaction near a model timestamp,
with no evidence that the order could have received that price, size or priority.
"""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
from math import isfinite
from pathlib import Path
import re
from statistics import median, fmean
from zipfile import ZipFile

RAW = Path(".cache/raw")
OUT = Path("results")
FOLDER = OUT/"prints"
HEADER = b"MarketCenter|Symbol|Date|Time|ShortType|Size|Price|LinkIndicator|"
OFFSETS = {"early":-60, "same":0, "late":60}
COUNT = {"B.S":222, "C.X":169, "M.B.QQQ":134, "T.X":4}
CUTOFF = "2026-12"
OPEN = 9*3600+30*60


def check(ok,*details):
    if not ok:
        raise ValueError(details)


def rows(path):
    with path.open(newline="",encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write(name,data):
    if not data:
        raise ValueError(name)
    with (FOLDER/(name+".csv")).open("w",newline="",encoding="utf-8") as f:
        w=csv.DictWriter(f,fieldnames=data[0].keys(),lineterminator="\n")
        w.writeheader()
        for row in data:
            w.writerow({k:format(v,".12g") if isinstance(v,float) else v for k,v in row.items()})


def orders(source):
    flags={(r["date"],r["symbol"]) for r in rows(source/"transfer/flags.csv") if r["rule"]=="T.X"}
    combined=[r for r in rows(source/"orders.csv") if r["rule"] in ("B.S","C.X")]
    combined+=[dict(r,symbol="QQQ") for r in rows(source/"cycle/orders.csv")
               if r["rule"]=="M.B.QQQ"]
    combined+=[r for r in rows(source/"transfer/orders.csv")
               if r["rule"]=="T.X" and (r["date"],r["symbol"]) in flags]
    check(Counter(r["rule"] for r in combined)==COUNT,"order counts")
    check(len({(r["rule"],r["date"],r["symbol"]) for r in combined})==len(combined),"duplicate")
    check(all(r["outage"]=="0" and int(r["qty"])>0 for r in combined),"review flagged exit")
    return combined


def read_month(path,requests):
    """Scan all rows and check the footer, without unpacking a large data file.

    A time key is local to the stated reporting day. Keep only the windows
    attached to the fixed list of symbol-dates. Repeated prints are separate
    records, even when prices and sizes match. Ordering within a second is unknown.
    """
    ranges=defaultdict(list)
    for r in requests:
        token=(r["symbol"]+"|"+r["date"].replace("-","")).encode("ascii")
        for side in ("entry","exit"):
            t=OPEN+int(r[side+"_sec"])
            ranges[token].append((t-60,t+120))
    check(ranges,path,"no orders")
    pattern=re.compile(rb"N\|("+b"|".join(re.escape(k) for k in sorted(ranges))+rb")\|")
    tape=defaultdict(lambda:defaultdict(list))
    lines=delimiters=market_rows=matched=used=0
    with ZipFile(path) as archive:
        check(len(archive.infolist())==1,path,"member count")
        with archive.open(archive.infolist()[0]) as raw:
            check(raw.readline().strip()==HEADER,path,"header")
            while chunk:=raw.read(4<<20):
                if not chunk.endswith(b"\n"):
                    chunk+=raw.readline()
                lines+=chunk.count(b"\n")+int(not chunk.endswith(b"\n"))
                delimiters+=chunk.count(b"|")
                market_rows+=chunk.count(b"\nN|")+int(chunk.startswith(b"N|"))
                last=chunk[-100:].splitlines()[-1].strip()
                for hit in pattern.finditer(chunk):
                    if hit.start() and chunk[hit.start()-1]!=10:
                        continue
                    matched+=1
                    end=chunk.index(b"\n",hit.end())
                    time,tag,size,price,link,empty=chunk[hit.end():end].rstrip(b"\r").split(b"|")
                    check(tag in (b"S",b"E") and not empty,path,tag)
                    h,m,s=map(int,time.split(b":"))
                    check(0<=h<24 and 0<=m<60 and 0<=s<60,path,time)
                    t=h*3600+m*60+s
                    k=hit.group(1)
                    if not any(start<=t<stop for start,stop in ranges[k]):
                        continue
                    q,p=float(size),float(price)
                    if min(q,p)>0 and isfinite(q+p):
                        tape[k][t].append((p,q))
                        used+=1
    check(last.isdigit() and int(last)==lines-1==market_rows and delimiters==market_rows*8,
          path,"footer or market",last,lines,market_rows,delimiters)
    return tape,dict(file=path.name,rows=market_rows,orders=len(requests),
                     symbol_days=len(ranges),same_day_prints=matched,window_prints=used)


def lookup(tape,at):
    """Median of transaction prices in the first nonempty second, not a quote."""
    marks=[t for t in range(at,at+60) if t in tape]
    if not marks:
        return None,None,0.,0.
    stamp=marks[0]
    px=median(x for x,q in tape[stamp])
    q12=sum(q for t in marks if t<at+12 for x,q in tape[t])
    q60=sum(q for t in marks for x,q in tape[t])
    return px,stamp-at,q12,q60


def event(r,tape):
    raw_bp=float(r["gross_bp"])
    key=(r["symbol"]+"|"+r["date"].replace("-","")).encode("ascii")
    result={k:r[k] for k in ("rule","date","symbol","qty","entry_sec","exit_sec","gross_bp")}
    result["available"]=int(tape is not None)
    for label,offset in OFFSETS.items():
        prices=[]
        for side in ("entry","exit"):
            t=OPEN+int(r[side+"_sec"])+offset
            p,lag,q12,q60=(lookup(tape.get(key,{}),t) if tape is not None
                           else (None,None,None,None))
            prices.append(p)
            result[f"{label}_{side}_lag"]=lag
            if label=="same":
                result[f"{side}_shares_12"]=q12
                result[f"{side}_shares_60"]=q60
        a,b=prices
        result[label+"_delta_bp"]=1e4*(b/a-1)-raw_bp if a and b else None
    return result


def percentile(values,percent):
    if not values:
        return None
    ordered=sorted(values)
    i=(len(ordered)-1)*percent/100.
    k=int(i)
    return ordered[k]+(i-k)*(ordered[min(k+1,len(ordered)-1)]-ordered[k])


def errors(values):
    absolute=list(map(abs,values))
    return dict(pairs=len(values),mean_delta_bp=fmean(values) if values else None,
                med_delta_bp=median(values) if values else None,
                med_abs_bp=median(absolute) if values else None,
                p95_abs_bp=percentile(absolute,95),max_abs_bp=max(absolute,default=None))


def aggregate(data):
    summary,clock=[],[]
    for name in sorted(COUNT):
        all_rows=[r for r in data if r["rule"]==name]
        rows=[r for r in all_rows if r["available"]]
        for horizon in (12,60):
            fields=dict(rule=name,seconds=horizon,orders=len(all_rows),published=len(rows),
                        unpublished=len(all_rows)-len(rows))
            for side in ("entry","exit"):
                lags=[r["same_"+side+"_lag"] for r in rows]
                lags=[n for n in lags if n is not None and n<horizon]
                fields[side+"_hits"]=len(lags)
                fields[side+"_med_lag"]=median(lags) if lags else None
            paired=[r for r in rows if r["same_delta_bp"] is not None and
                    max(r["same_entry_lag"],r["same_exit_lag"])<horizon]
            fields["both_at_least_order_size"]=sum(
                min(r[side+"_shares_"+str(horizon)] for side in ("entry","exit"))>=int(r["qty"])
                for r in paired)
            summary.append(dict(**fields,**errors([r["same_delta_bp"] for r in paired])))
        common=[r for r in rows if all(r[x+"_delta_bp"] is not None for x in OFFSETS)]
        for label,offset in OFFSETS.items():
            clock.append(dict(rule=name,offset_sec=offset,
                              **errors([r[label+"_delta_bp"] for r in common])))
    return summary,clock


def one_month(args):
    record,items,download=args
    from sources import fetch
    fetch(record,offline=not download)
    tape,qc=read_month(RAW/record["file"],items)
    print(qc["file"],qc["rows"],"public reports checked",flush=True)
    return [event(r,tape) for r in items],qc


def main(source,download,workers):
    raw=rows(Path("print_inputs.csv"))
    by_month=defaultdict(list)
    missing=[]
    for r in orders(source):
        if r["date"][:7]>=CUTOFF:
            missing.append(event(r,None))
        else:
            by_month[r["date"][:7].replace("-","")].append(r)
    files={r["file"][6:12]:r for r in raw}
    check(len(raw)==len(files)==39 and set(by_month)==set(files),"month coverage")
    FOLDER.mkdir(parents=True,exist_ok=True)
    RAW.mkdir(parents=True,exist_ok=True)
    params=[(files[m],by_month[m],download) for m in sorted(files)]
    results,coverage=list(missing),[]
    with ProcessPoolExecutor(max_workers=workers) as executor:
        for portion,audit in executor.map(one_month,params):
            results.extend(portion)
            coverage.append(audit)
    results.sort(key=lambda z:(z["rule"],z["date"],z["symbol"]))
    summary,clock=aggregate(results)
    for name,records in [("events",results),("coverage",coverage),("summary",summary),("clock",clock)]:
        write(name,records)
    print("NYSE TRF time and price check complete. Orders unchanged.")


if __name__=="__main__":
    cli=ArgumentParser(description=__doc__)
    cli.add_argument("--source",type=Path,default=OUT,help="published or freshly generated order tables")
    cli.add_argument("--workers",type=int,choices=[1,2],default=2)
    cli.add_argument("--download",action="store_true",help="retrieve missing public files")
    args=cli.parse_args()
    main(args.source,args.download,args.workers)
