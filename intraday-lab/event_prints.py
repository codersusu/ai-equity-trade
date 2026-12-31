"""Price plausibility for one previously identified QQQ round trip.

This is a read-only, ex-post cross-check. It cannot establish liquidity,
side, arrival time or execution for a specific investor. The four facilities
remain separate; the pooled row uses all prints in the first observed second.
"""
from argparse import ArgumentParser
import csv
from decimal import Decimal as D
from pathlib import Path
from statistics import median
from zipfile import ZipFile

DATE="2025-04-09"
SYMBOL="QQQ"
DIRECTORY=Path("results")
RAW=Path(".cache/raw")
VENUES={"ADF":"D","Carteret":"Q","Chicago":"B","NYSE_TRF":"N"}


def records(path):
    with path.open(encoding="utf-8",newline="") as src:
        return list(csv.DictReader(src))


def require(ok,*detail):
    if not ok:
        raise ValueError(detail)


def prints(path,venue):
    """Independent line reader with Decimal prices and sizes, no regex."""
    selected=[]
    total=0
    prefix=(VENUES[venue]+"|QQQ|20250409|").encode("ascii")
    footer=None
    with ZipFile(path) as archive:
        item,=archive.infolist()
        with archive.open(item) as f:
            require(f.readline().strip().split(b"|")==[
                b"MarketCenter",b"Symbol",b"Date",b"Time",b"ShortType",b"Size",b"Price",
                b"LinkIndicator",b""],venue,"header")
            for line in f:
                if line[:2]!=prefix[:2]:
                    require(line.strip().isdigit() and footer is None,venue,"unexpected center or footer")
                    footer=int(line)
                    continue
                total+=1
                if not line.startswith(prefix):
                    continue
                fields=line.decode("ascii").split("|")
                require(fields[4] in ("S","E"),venue,"unexpected trade type")
                price,size=map(D,(fields[6],fields[5]))
                if not (price.is_finite() and size.is_finite() and min(price,size)>0):
                    continue
                hour,minute,second=map(int,fields[3].split(":"))
                clock=3600*hour+60*minute+second
                selected.append((clock,price,size))
    require(total==footer,venue,"record count",total,footer)
    return total,selected


def side(tape,time,window):
    visible=[(t,p,q) for t,p,q in tape if time<=t<time+window]
    if not visible:
        return (None,0,0,None)
    first=min(t for t,p,q in visible)
    reference=median([p for t,p,q in visible if t==first])
    return first-time,len(visible),sum(q for t,p,q in visible),reference


def summarize(venue,tape,order,seconds):
    row=dict(facility=venue,seconds=seconds)
    prices=[]
    for leg in ("entry","exit"):
        timestamp=34200+int(order[leg+"_sec"])
        lag,count,volume,price=side(tape,timestamp,seconds)
        row[leg+"_lag"]=lag
        row[leg+"_prints"]=count
        row[leg+"_shares"]=volume
        prices.append(price)
    row["gross_bp"]=row["delta_bp"]=None
    if all(prices):
        gross=(prices[1]/prices[0]-1)*10000
        row["gross_bp"]=round(gross,9)
        row["delta_bp"]=round(gross-D(order["gross_bp"]),9)
    return row


def execute(root,inputs):
    order,=[r for r in records(root/"orders.csv") if r["rule"]=="B.S" and r["date"]==DATE]
    require((order["symbol"],order["qty"],order["entry_sec"],order["exit_sec"])==
            (SYMBOL,"65","3615","23117"),"Unexpected event")
    require(set(inputs)==set(VENUES),inputs)
    example,coverage=[],[]
    combined=[]
    for venue in VENUES:
        path=inputs[venue]
        count,tape=prints(path,venue)
        print(venue,count,"reports,",len(tape),"event symbol prints",flush=True)
        coverage.append(dict(facility=venue,file=path.name,rows=count,event_prints=len(tape)))
        combined.extend(tape)
        example.extend(summarize(venue,tape,order,n) for n in (1,12,60))
    example.extend(summarize("pooled",combined,order,n) for n in (1,12,60))
    return example,coverage


def main(root,download):
    from sources import fetch
    files=records(Path("event_inputs.csv"))
    files.extend(r for r in records(Path("print_inputs.csv")) if r["file"]=="FNYXsh202504.zip")
    require(len(files)==4,"file count")
    for row in files:
        fetch(row,offline=not download)
    data,counts=execute(root,{r["used_for"]:RAW/r["file"] for r in files})
    folder=DIRECTORY/"prints"
    folder.mkdir(exist_ok=True,parents=True)
    for name,table in (("policy_event",data),("policy_files",counts)):
        with (folder/(name+".csv")).open("w",encoding="utf-8",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=table[0],lineterminator="\n")
            writer.writeheader()
            writer.writerows(table)


if __name__=="__main__":
    cli=ArgumentParser(description=__doc__)
    cli.add_argument("--source",type=Path,default=DIRECTORY)
    cli.add_argument("--download",action="store_true")
    args=cli.parse_args()
    main(args.source,args.download)
