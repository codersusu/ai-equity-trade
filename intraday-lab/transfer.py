"""Descriptive pre-2020 transfer. Never replace the registered 34-test family."""
import argparse
from collections import defaultdict
import numpy as np
import pandas as pd

from account import ALL, EXTRA, BASE, replay
from archive_io import acquire
from history import aggregate
from cycle_history import archived as cycle_check
from market import (CACHE, OUT, FUNDS, Intent, MinuteBook, prior_and_close,
                    spy_history)
from participation import report as capacity
from run import holdout_checks
from signals import spy
from stats import (circular, compounds, holm, performance, summarize)

WINDOW = ("2015-01-02","2019-12-31")
FOLDER = OUT/"transfer"
LEDGERS = CACHE/"ledgers"
EXTENDED = ALL + [sc for sc in EXTRA if sc.outage_loss]


def high(bars):
    value = (np.max(bars.high[:,:30],axis=1)-np.min(bars.low[:,:30],axis=1))/bars.open[:,0]
    return np.isfinite(value) & (value>=.01)


def funds(book):
    names = sorted(FUNDS)
    cal = book.cal
    returns = np.column_stack([book.bars[s].close[:,59]/book.bars[s].close[:,0]-1 for s in names])
    active = cal.full & np.isfinite(returns).all(1) & (returns>0).all(1)
    result = {"T.S":[]}
    for i in np.flatnonzero(active):
        j = int(np.argmax(returns[i]))
        s = names[j]
        result["T.S"].append(Intent(i,s,60,61,386,book.bars[s].close[i,59],score=returns[i,j]))
    for s in ["QQQ","IWM"]:
        b = book.bars[s]
        prev, _ = prior_and_close(s,cal.dates)
        both = high(b) & cal.full & np.isfinite(b.close[:,359])
        for kind,k in [("G",29),("H",359)]:
            gates = both & (b.close[:,k]>prev)
            result[f"T.{kind}.{s}"] = [Intent(i,s,360,361,385,b.close[i,359])
                                         for i in np.flatnonzero(gates)]
    return result


def strength(book, orders):
    names = sorted(FUNDS)
    cal = book.cal
    eq = np.column_stack([book.bars[s].open[:,386]/book.bars[s].open[:,61]-1 for s in names])
    common = np.isfinite(eq).all(1) & cal.full
    chosen = np.full(len(cal.dates),np.nan)
    for o in orders:
        if common[o.day]:
            chosen[o.day] = eq[o.day,names.index(o.symbol)]
    days = cal.dates
    rows = []
    for period in ["all",2015,2016,2017,2018,2019]:
        keep = (days >= WINDOW[0]) if period=="all" else (days.year==period)
        active = keep & np.isfinite(chosen)
        diff = np.where(active, chosen-eq.mean(axis=1),0.)[keep]
        interval = circular(diff)
        rows.append(dict(period=period,common=int((keep&common).sum()),
                         activated_with_all_quotes=active.sum(),
                         eq_all_bp=eq[keep&common].mean()*1e4,
                         eq_active_bp=eq[active].mean()*1e4,
                         selected_bp=chosen[active].mean()*1e4,
                         pick_bp=(chosen[active]-eq[active].mean(axis=1)).mean()*1e4,
                         pick_day_bp=diff.mean()*1e4,pick_day_low_bp=interval["low_bp"],
                         pick_day_high_bp=interval["high_bp"]))
    return pd.DataFrame(rows)


def spy_high_range():
    cal, bars, _ = spy_history()
    book = MinuteBook(cal,bars)
    orders,_ = spy(book)
    rows = []
    flag = high(bars["SPY"])
    for label,first,last in [("development","2007-01-01","2013-12-31"),
                             ("validation","2014-01-01","2019-12-31"),
                             ("holdout","2020-01-02","2026-03-31"),
                             ("holdout_without_Mar2020","2020-01-02","2026-03-31")]:
        mask = flag & cal.full
        if label.endswith("Mar2020"):
            mask &= ~((cal.dates.year==2020)&(cal.dates.month==3))
        for rule in ["A.G","A.H"]:
            sub = [o for o in orders[rule] if mask[o.day]]
            x = replay(book,sub,first,last)
            rs = x.daily.ret
            active = x.daily.fills.gt(0)
            rows.append(dict(rule=rule,period=label,**summarize(x),
                             best5_removed_pct=100*compounds(rs.drop(rs.nlargest(5).index)),
                             mean_active_bp=rs[active].mean()*1e4,**circular(rs)))
    return pd.DataFrame(rows)


def selected_account(tables, book, name, pool, labels):
    capital_slots = 3 if name in ("T.X","T.Y","T.Z","fixed65") else 1
    base = replay(book,pool,*WINDOW,BASE,slots=capital_slots,detail=True)
    t = base.trades
    d = base.daily
    for year,g in d.groupby(d.index.year):
        tables["years"].append(dict(rule=name,year=year,trades=int(g.fills.sum()),
                                     active=g.fills.gt(0).sum(),**performance(g.ret)))
    for kind in ("trades","daily","missed"):
        getattr(base,kind).to_csv(LEDGERS/f"{name}_holdout_{kind}.csv",index=kind=="daily")
    if name=="fixed65":
        tables["narrow"].append(dict(rule=name,**summarize(base)))
        return
    if t.empty:
        raise ValueError(f"{name} produced zero trades. Inspect coverage.")
    if not set(t.symbol).issubset(set(labels)|set(FUNDS)):
        raise ValueError(f"{name} unclassified names")
    variants = {s.name: (base if s==BASE else replay(book,pool,*WINDOW,s,slots=capital_slots))
                for s in EXTENDED}
    holdout_checks(tables,name,base,variants,None,labels=labels)
    # No filtering of these observations. They qualify the evidence.
    abnormal = t[(t.outage>0) | (t.gross_bp.abs()>1000) |
                 ((t.entry/t.reference-1).abs()>.05) | (t.mae_bp < -1500)]
    for row in abnormal.itertuples():
        tables["flags"].append(dict(rule=name,date=row.date,symbol=row.symbol,outage=row.outage,
                                     entry_gap_bp=1e4*(row.entry/row.reference-1),
                                     gross_bp=row.gross_bp,mae_bp=row.mae_bp,gaps=row.gaps))
    if name=="T.X":
        capacity(name,book,pool,*WINDOW,folder=FOLDER)


def member_attribution(targets):
    eligible = targets.set_index("symbol")
    result = []
    for rule in ["T.X","T.Y","T.Z"]:
        t = pd.read_csv(LEDGERS/f"{rule}_holdout_trades.csv",parse_dates=["date"])
        d = pd.read_csv(LEDGERS/f"{rule}_holdout_daily.csv",parse_dates=["date"]).set_index("date")
        for criterion in ("in_index_at_end","fixed65"):
            group = t.symbol.map(eligible[criterion])
            if group.isna().any():
                raise ValueError("Membership classification missing")
            for keep,block in t.groupby(group):
                subset = block.groupby("date").contribution.sum().reindex(d.index,fill_value=0)
                result.append(dict(rule=rule,condition=criterion,value=keep,
                                   symbols=block.symbol.nunique(),trades=len(block),
                                   pnl_dollars=block.pnl.sum(),without_pct=100*compounds(d.ret-subset)))
    return pd.DataFrame(result)


def run():
    FOLDER.mkdir(exist_ok=True,parents=True)
    LEDGERS.mkdir(exist_ok=True,parents=True)
    tape,pools,etfs,quality,targets,comparison = aggregate(verbose=True)
    labels = pd.read_csv("history_groups.csv").set_index("symbol").group.to_dict()
    if set(labels)!=set(targets.symbol):
        raise ValueError("Review sector labels and constituents")
    for frame,stem in ((quality,"coverage"),(targets,"members"),(comparison,"funds")):
        frame.to_csv(FOLDER/f"{stem}.csv",index=False,float_format="%.8g")
    fund_pool = funds(etfs)
    tables = defaultdict(list)
    for name,pool in sorted({**pools,**fund_pool}.items()):
        print(name,len(pool),"instructions before date filtering",flush=True)
        selected_account(tables,etfs if name in fund_pool else tape,name,pool,labels)
    for key,rows in tables.items():
        frame = pd.DataFrame(rows)
        if key=="holdout":
            if len(frame)!=8 or frame.rule.nunique()!=8:
                raise ValueError("Incomplete diagnostic family")
            frame["holm_8_p"] = holm(frame.p)
            key="summary"
        if key=="daily":
            frame = frame[["rule","date","ret","orders","fills","exposure"]]
        frame.to_csv(FOLDER/f"{key}.csv",index=False,date_format="%Y-%m-%d",
                     float_format="%.12g" if key in ("daily","orders") else "%.8g")
    for frame,stem in ((strength(etfs,fund_pool["T.S"]),"strength"),
                        (spy_high_range(),"spy_regime"),(member_attribution(targets),"membership")):
        frame.to_csv(FOLDER/f"{stem}.csv",index=False,float_format="%.8g")
    cycle_check(etfs,FOLDER)
    print("Transfer diagnostics saved to", FOLDER)


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--verified",action="store_true",help="skip rehash after archive_io.py")
    if not cli.parse_args().verified:
        acquire(offline=True)
    run()
