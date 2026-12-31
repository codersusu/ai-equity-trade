"""Read one archived month at a time and mask prices by effective membership.

Output in memory is restricted to regular sessions and the historical index
members plus the three ETFs. The timing and identifier mask applies before
rolling features are computed. No current constituent list is read.
"""
from collections import Counter
from dataclasses import replace
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from market import (Calendar, Bars, FIELDS, FUNDS, Fill, MinuteBook, RAW,
                    sessions, valid_ohlc)
from signals import panel

MONTHS = pd.period_range("2014-12", "2019-12", freq="M")
FULL = ("2014-12-01", "2019-12-31")


def membership(dates):
    """Compare two representations, not independent upstream histories."""
    changes = pd.read_csv(RAW/"sp500-changes.csv", keep_default_na=False,
                          parse_dates=["date"]).sort_values("date")
    spans = pd.read_csv(RAW/"sp500-intervals.csv", keep_default_na=False)
    if changes.date.duplicated().any() or spans.duplicated().any():
        raise ValueError("Duplicate membership date or interval")
    spans["first"] = pd.to_datetime(spans.start_date)
    spans["last"] = pd.to_datetime(spans.end_date).fillna(pd.Timestamp("2100-01-01"))
    spans = spans[(spans["first"] <= dates.max()) & (spans["last"] > dates.min())]
    flags = pd.DataFrame(False, index=dates, columns=sorted(spans.ticker.unique()))
    for s, _, _, _, start, end in spans.itertuples(index=False, name=None):
        mask = (dates >= start) & (dates < end)
        if flags.loc[mask, s].any():
            raise ValueError(f"{s} appears twice")
        flags.loc[mask, s] = True
    sets = [set(row.split(",")) for row in changes.tickers]
    index = changes.date.searchsorted(dates, side="right")-1
    for j,k in enumerate(index):
        actual = set(flags.columns[flags.values[j]])
        if k<0 or actual != sets[k]:
            raise ValueError(f"Constituents disagree at {dates[j]}: {actual ^ sets[k]}")
    if not flags.sum(axis=1).between(490,515).all():
        raise ValueError("Unexpected constituent count")
    return flags


def source(month, names):
    # Decode just the columns/rows needed. Use a single logical time zone
    # conversion before matching e.g. the March and November DST changes.
    pf = pq.ParquetFile(RAW/f"finn-{month}.parquet")
    if pf.schema_arrow.field("timestamp").type.tz != "UTC":
        raise ValueError(f"Unexpected time zone {month}")
    keys = pa.array(names, type=pa.string())
    pieces = []
    for batch in pf.iter_batches(batch_size=262144, columns=["ticker", "timestamp"]+FIELDS):
        part = batch.filter(pc.is_in(batch.column(0), value_set=keys))
        if part.num_rows:
            pieces.append(part)
    if not pieces:
        raise ValueError(f"Empty source {month}")
    data = pa.Table.from_batches(pieces).to_pandas(categories=["ticker"])
    t = pd.DatetimeIndex(data.pop("timestamp"))
    data.index = t.tz_convert("America/New_York").tz_localize(None)
    return data, pf.metadata.num_rows


def month_bars(frame, cal, member):
    eligibility = member.copy()
    for symbol in FUNDS:
        eligibility[symbol] = True
    names = eligibility.columns
    total_days = len(cal.dates)
    stamps = frame.index
    if not cal.dates.equals(eligibility.index):
        raise ValueError("Mismatched calendar and membership")
    ids = names.get_indexer(frame.ticker)
    day = cal.dates.get_indexer(stamps.normalize())
    minute = stamps.hour.to_numpy()*60+stamps.minute.to_numpy()-570
    regular = (day>=0) & (ids>=0) & (minute>=0) & (minute<390) & cal.full[day]
    inside = regular & eligibility.to_numpy()[day, ids]
    if (stamps[inside].asi8 % (60*10**9)).any():
        raise ValueError("Subminute timestamps in minute data")
    # Composite ID is invertible into (symbol, session, minute).
    key = ((ids[inside]*total_days+day[inside])*390+minute[inside]).astype("int64")
    f = frame.loc[inside,FIELDS].copy()
    f.index = pd.Index(key)
    duplicate = f.index.duplicated(keep=False)
    repeats = conflicts = 0
    if duplicate.any():
        potential = f[duplicate].reset_index(names="key")
        deduped = potential.drop_duplicates()
        repeats = len(potential)-len(deduped)
        conflict = deduped.key.duplicated(keep=False)
        conflicts = int(conflict.sum())
        f = pd.concat([f[~duplicate], deduped.loc[~conflict].set_index("key")])
    valid = valid_ohlc(f)
    shape = (len(names), total_days, 390)
    cube = np.full((len(FIELDS), *shape), np.nan)
    slots = f.index.values[valid]
    for j, field in enumerate(FIELDS):
        cube[j].reshape(-1)[slots] = f[field].to_numpy()[valid]
    bars = {s: Bars(*cube[:,n]) for n,s in enumerate(names)}
    counts = np.isfinite(cube[0]).sum(2)
    allowed = eligibility.to_numpy().T & cal.full
    stock = ~names.isin(FUNDS)
    mask = allowed & stock[:,None]
    expected = mask.sum()
    details = dict(stock_names=int(stock.sum()), member_days=expected,
                   names_never_seen=int((counts[stock].sum(1)==0).sum()),
                   observed_member_days=int(((counts>0)&mask).sum()),
                   dense_member_days=int(((counts>=375)&mask).sum()),
                   fraction_minutes_pct=100*counts[mask].sum()/max(1,390*expected),
                   full_days=int(cal.full.sum()), trading_days=len(cal.dates),
                   first5_complete=int((np.isfinite(cube[0,:,:,:5]).all(2)&mask).sum()),
                   duplicate_rows=repeats, conflict_rows=conflicts, invalid=int((~valid).sum()))
    assert not counts[~allowed].any()
    by_name = {s: (int(allowed[i].sum()), int((counts[i]>0).sum()), int(counts[i].sum()))
               for i,s in enumerate(names) if stock[i]}
    return bars, details, by_name


def load(month, calendar, flags):
    sel = calendar.dates.to_period("M")==month
    cal = Calendar(calendar.dates[sel], calendar.full[sel])
    members = flags.loc[cal.dates]
    members = members.loc[:,members.any(axis=0)]
    frame,n = source(month, list(members.columns)+list(FUNDS))
    bars, details, by_name = month_bars(frame, cal, members)
    details.update(month=str(month), source_records=n)
    return cal, bars, details, by_name


def past_and_present(previous, cal, bars):
    if previous is None:
        return cal,bars,0
    old,old_bars = previous
    size = len(old.dates)
    all_dates = Calendar(old.dates.append(cal.dates), np.r_[old.full, cal.full])
    combined = {}
    missing = np.full((size,390), np.nan)
    for symbol,z in bars.items():
        p = old_bars.get(symbol)
        combined[symbol] = Bars(*(np.vstack([getattr(p,k) if p is not None else missing, getattr(z,k)])
                                  for k in FIELDS))
    return all_dates, combined, size


def tail(cal,bars):
    i = np.flatnonzero(cal.full)[-20:]
    return (Calendar(cal.dates[i],cal.full[i]),
            {s: Bars(*(getattr(b,k)[i] for k in FIELDS)) for s,b in bars.items()})


class Tape:
    """Retain the price history for ordered symbol-days, not the entire panel."""
    def __init__(self, cal):
        self.cal = cal
        self.days = {}

    def add(self, i, name, bar, offset):
        key = (i,name)
        if key in self.days:
            return
        local = Calendar(self.cal.dates[i:i+1], self.cal.full[i:i+1])
        part = Bars(*(getattr(bar,k)[offset:offset+1].copy() for k in FIELDS))
        self.days[key] = MinuteBook(local,{name:part})

    def day_bars(self, o):
        return self.days[o.day,o.symbol].bars[o.symbol]

    def fill(self, o, buy, timing):
        book, local = self.days[o.day,o.symbol], replace(o,day=0)
        if not buy:
            minute = o.exit+(2 if timing=="late" else 0)
            if not np.isfinite(self.day_bars(o).open[0,minute:]).any():
                entry = book.fill(local,True,timing)
                return Fill(entry.price,23400,outage=True)
        return book.fill(local,buy,timing)

    def adverse(self, o, first, last):
        return self.days[o.day,o.symbol].adverse(replace(o,day=0),first,last)


def stock_orders(cal, bars, old, target, tape, intersection):
    for sub in [False, True]:
        scope = ({k:v for k,v in bars.items() if k in intersection or k in FUNDS}
                 if sub else bars)
        for tag, pool in panel(MinuteBook(cal,scope)).items():
            if sub and tag!="C.X":
                continue
            label = "fixed65" if sub else tag.replace("C.", "T.")
            for o in pool:
                if o.day < old:
                    continue
                i = tape.cal.dates.get_loc(cal.dates[o.day])
                tape.add(i,o.symbol,bars[o.symbol],o.day)
                target[label].append(replace(o,day=i))


def fund_audit(cal, month, bars, previous):
    """Same-day end-of-session reliability and minute availability."""
    from sources import yahoo
    rows = []
    for s in FUNDS:
        b = bars[s]
        daily = yahoo(RAW/f"{s}_1d.json").reindex(cal.dates)
        complete = cal.full & np.isfinite(b.open[:,0]) & np.isfinite(b.close[:,389])
        close_diff = np.abs(b.close[complete,389]/daily.close.values[complete]-1)*10000
        open_diff = np.abs(b.open[complete,0]/daily.open.values[complete]-1)*10000
        vol = np.nansum(b.volume[complete],axis=1)/daily.volume.values[complete]
        count = np.isfinite(b.open).sum(1)
        quality = dict(symbol=s,month=str(month),days=int(cal.full.sum()),
                       empty=int((cal.full&(count==0)).sum()),
                       minutes=int(count.sum()),coverage_pct=count.sum()/cal.full.sum()/3.9,
                       endpoints=int(complete.sum()),
                       open_med_abs_bp=np.nanmedian(open_diff) if len(open_diff) else np.nan,
                       close_med_abs_bp=np.nanmedian(close_diff) if len(close_diff) else np.nan,
                       close_max_abs_bp=np.nanmax(close_diff) if len(close_diff) else np.nan,
                       volume_ratio=np.nanmedian(vol) if len(vol) else np.nan)
        if s=="SPY" and previous is not None:
            compare = previous.reindex(cal.dates).to_numpy()
            gap = np.abs(b.close/compare-1)*10000
            # SPY reference is entirely absent in August 2016. Zero pairs
            # are different from observing a zero price discrepancy.
            overlap = int(np.isfinite(gap).sum())
            quality.update(minute_overlap=overlap,
                           minute_median_abs_bp=np.nanmedian(gap) if overlap else np.nan,
                           minute_p99_abs_bp=np.nanpercentile(gap,99) if overlap else np.nan)
        rows.append(quality)
    return rows


def aggregate(months=MONTHS, verbose=False):
    """Construct the sparse tape. No P&L is calculated in this pass."""
    from collections import defaultdict
    from market import spy_history
    calendar = sessions(*FULL)
    flags = membership(calendar.dates)
    fixed = set(pd.read_csv("stocks.csv").symbol)
    spy_cal, spy_ref, _ = spy_history()
    previous = pd.DataFrame(spy_ref["SPY"].close,index=spy_cal.dates)
    tape = Tape(calendar)
    masks = {s: np.full((len(FIELDS),len(calendar.dates),390),np.nan) for s in FUNDS}
    quality, cross = [], []
    individual = defaultdict(Counter)
    signals = defaultdict(list)
    history = None
    for month in months:
        cal,bars,q,counts = load(month, calendar, flags)
        for ticker,(n,seen,minutes) in counts.items():
            individual[ticker].update(member_days=n,observed_days=seen,valid_minutes=minutes)
        quality.append(q)
        cross.extend(fund_audit(cal,month,bars,previous))
        idx = calendar.dates.get_indexer(cal.dates)
        for s in FUNDS:
            for j,k in enumerate(FIELDS):
                masks[s][j,idx] = getattr(bars[s],k)
        window, joint, skip = past_and_present(history,cal,bars)
        if month!=MONTHS[0]:
            stock_orders(window,joint,skip,signals,tape,fixed)
        history = tail(window,joint)
        del bars,joint
        if verbose:
            print("Loaded",month,q["observed_member_days"],"of",q["member_days"],flush=True)
    stats = pd.DataFrame([dict(symbol=k,in_index_at_end=bool(flags[k].iloc[-1]),
                               fixed65=k in fixed,**v) for k,v in sorted(individual.items())])
    funds = MinuteBook(calendar,{s:Bars(*arr) for s,arr in masks.items()})
    return tape, signals, funds, pd.DataFrame(quality), stats, pd.DataFrame(cross)
