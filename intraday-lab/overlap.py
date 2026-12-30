"""Same dates, different minute sources. Diagnostic only.

For a fixed source of instructions we retain the decision price, the size cap,
ranking and clock. The execution tape supplies prices and missing prints only.
Each account still sizes from its own prior-day settled cash. 'matched' compares
identical stock-dates and is never used to select a simulated order.
"""
import argparse
import csv
from pathlib import Path
import numpy as np
import pandas as pd

from account import replay
from history import Tape, load
from market import Bars, FIELDS, FUNDS, MinuteBook, OUT, sessions, stock_history
from signals import panel
from sources import fetch, verify
from stats import summarize

START, END = "2026-01-02", "2026-03-31"
WARM = "2025-12-01"
FOLDER = OUT/"overlap"
MONTHS = pd.period_range(WARM, END, freq="M")


def get_overlap(offline):
    with Path("overlap_inputs.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if [r["file"] for r in rows] != [f"finn-{month}.parquet" for month in MONTHS]:
        raise ValueError("Check monthly overlap manifest")
    for row in rows:
        fetch(row, offline)


def reference(cal):
    full, values, _ = stock_history()
    i = full.dates.get_indexer(cal.dates)
    if (i<0).any() or not np.array_equal(cal.full,full.full[i]):
        raise ValueError("Sessions differ")
    return MinuteBook(cal,{s:Bars(*(getattr(b,k)[i] for k in FIELDS)) for s,b in values.items()})


def monthly(cal,names):
    stocks = sorted(set(names)-set(FUNDS))
    if len(stocks)!=65:
        raise ValueError("Incorrect stock universe")
    flags = pd.DataFrame(True,index=cal.dates,columns=stocks)
    blocks = []
    audit = []
    dates = []
    for month in MONTHS:
        part, bars, q, _ = load(month,cal,flags)
        dates.extend(part.dates)
        audit.append(q)
        blocks.append(bars)
    if not pd.DatetimeIndex(dates).equals(cal.dates):
        raise ValueError("Session order mismatch")
    values = {s:Bars(*(np.vstack([getattr(b[s],k) for b in blocks]) for k in FIELDS))
              for s in sorted(names)}
    return MinuteBook(cal,values), pd.DataFrame(audit)


def quality(c,m):
    if not c.cal.dates.equals(m.cal.dates) or set(c.bars)!=set(m.bars):
        raise ValueError("Cannot align feeds")
    days = c.cal.full & (c.cal.dates >= START)
    rows = []
    for s in sorted(c.bars):
        a,b = c.bars[s],m.bars[s]
        u,v = np.isfinite(a.close[days]),np.isfinite(b.close[days])
        ok = u & v
        rec = dict(symbol=s, etf=s in FUNDS, expected=ok.size, C_minutes=u.sum(),
                   M_minutes=v.sum(), matched=ok.sum(), C_empty=(~u.any(1)).sum(),
                   M_empty=(~v.any(1)).sum())
        if ok.any():
            vol_a,vol_b = a.volume[days][ok],b.volume[days][ok]
            dist = 1e4*np.abs(a.close[days][ok]/b.close[days][ok]-1)
            rec.update(volume_C_over_M_pct=100*vol_a.sum()/vol_b.sum(),
                       close_abs_med_bp=np.median(dist),close_abs_p95_bp=np.quantile(dist,.95),
                       close_abs_p99_bp=np.quantile(dist,.99),above25=int((dist>25).sum()),
                       max_abs_bp=dist.max())
        rows.append(rec)
    return pd.DataFrame(rows)


def selections(cal,left,right):
    rows = []
    for i,day in enumerate(cal.dates):
        if day < pd.Timestamp(START) or day > pd.Timestamp(END):
            continue
        a,b = ([o.symbol for o in pool if o.day==i] for pool in (left,right))
        common,union = set(a)&set(b),set(a)|set(b)
        if len(set(a))!=len(a) or len(set(b))!=len(b):
            raise ValueError("Duplicate instruction")
        rows.append(dict(date=day,C="|".join(a),M="|".join(b),C_n=len(a),M_n=len(b),
                         intersection=len(common),union=len(union),
                         identical_set=bool(union and set(a)==set(b)),
                         identical_rank=bool(union and a==b)))
    return pd.DataFrame(rows)


def crossed(books,instructions):
    rows,ledgers,daily = [],{},[]
    for name,pool in instructions.items():
        for label,book in books.items():
            tape = Tape(book.cal)
            for o in pool:
                tape.add(o.day,o.symbol,book.bars[o.symbol],o.day)
            led = replay(tape,pool,START,END,slots=3,detail=True)
            ledgers[name,label] = led
            stats = summarize(led)
            t = led.trades
            rows.append(dict(signal=name,fill=label,**stats,
                             gt1pct_entry=int((t.entry_participation_pct>1).sum()) if len(t) else 0))
            daily.append(led.daily[["ret","orders","fills","exposure"]].reset_index().assign(
                signal=name,fill=label))
    return pd.DataFrame(rows),pd.concat(daily,ignore_index=True),ledgers


def matched(ledgers):
    rows = []
    for s in ("C","M"):
        frames = []
        for feed in ("C","M"):
            t = ledgers[s,feed].trades
            keep = ["qty","entry","exit","outage","gross_bp","net_bp","entry_sec","exit_sec"]
            if t.empty:
                continue
            frames.append(t.set_index(["date","symbol"])[keep].add_prefix(feed+"_"))
        if len(frames)!=2:
            continue
        z = frames[0].join(frames[1], how="inner",validate="one_to_one")
        z["signal"] = s
        z["abs_buy_bp"] = (z.C_entry/z.M_entry-1).abs()*1e4
        z["abs_sell_bp"] = (z.C_exit/z.M_exit-1).abs()*1e4
        rows.append(z.drop(columns=["C_entry","M_entry","C_exit","M_exit"]).reset_index())
    return pd.concat(rows,ignore_index=True) if rows else pd.DataFrame(columns=["date","symbol"])


def run(offline=False,verified=False):
    if not verified:
        verify(offline,groups={"panel"})
    get_overlap(offline)
    cal = sessions(WARM, END)
    c = reference(cal)
    m,archive = monthly(cal,c.bars.keys())
    books = {"C":c, "M":m}
    signals = {k:panel(v)["C.X"] for k,v in books.items()}
    picks = selections(cal,signals["C"],signals["M"])
    q = quality(c,m)
    paths,daily,ledgers = crossed(books,signals)
    if not np.all(paths.signals.values == np.repeat([picks.C_n.sum(),picks.M_n.sum()],2)):
        raise ValueError("Lost instructions in tape exchange")
    FOLDER.mkdir(exist_ok=True,parents=True)
    for name,frame in [("archive",archive),("selection",picks),("quality",q),
                       ("summary",paths),("daily",daily),("matched",matched(ledgers))]:
        frame.to_csv(FOLDER/(name+".csv"),index=False,date_format="%Y-%m-%d",float_format="%.12g")
    print(paths[["signal","fill","trades","total_pct","unresolved"]].to_string(index=False))
    print("C and M orders, intersection, union:",
          picks[["C_n","M_n","intersection","union"]].sum().values)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--offline",action="store_true")
    cli.add_argument("--verified",action="store_true",help="skip rehash of primary panel only")
    run(**vars(cli.parse_args()))
