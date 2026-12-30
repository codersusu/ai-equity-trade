"""A separate one-percent-of-prints execution stress for the X breakout.

The original intents, order deadlines and cash constraints stay fixed. A
buy order can fill during its scheduled minute. Liquidation is attempted
in successive one-minute slices. Capacity is a simulated ex-post outcome,
never an input to ranking, scheduling or requested quantities.
"""
from collections import defaultdict
from dataclasses import dataclass
import math
import numpy as np
import pandas as pd

from account import BASE, START, economics, settle, size
from market import Fill, MinuteBook, OUT, stock_history
from run import SPLIT
from signals import panel
from stats import performance


@dataclass(frozen=True)
class Slice:
    quantity: int
    fill: Fill


def match(bars, day, minute, desired, buy, worst=False):
    vol = bars.volume[day, minute]
    if not (np.isfinite(vol) and vol >= 100):
        return None
    qty = min(desired, math.floor(vol/100))
    which = (["high"] if buy else ["low"]) if worst else ["open","high","low","close"]
    price = np.mean([getattr(bars,k)[day,minute] for k in which])
    if not np.isfinite(price) or price <= 0 or qty <= 0:
        return None
    return Slice(qty, Fill(price, minute*60, vol))


def execute(book, o, budget, worst):
    qty = size(o, .90*budget, BASE)
    result = dict(symbol=o.symbol, requested=qty, bought=0, sold=0, residual=0,
                  exit_tickets=0, debit=0., proceeds=0., pnl=0., deployed=0.)
    bars, day = ((book.day_bars(o), 0) if hasattr(book,"day_bars") else
                 (book.bars[o.symbol], o.day))
    assert o.entry == 16 and o.exit == 385
    first = match(bars, day, o.entry, qty, True, worst)
    if first is None:
        return result
    debit, _, _ = economics(first.quantity,first.fill,first.fill,BASE,True)
    if debit>budget:
        return result
    remaining = first.quantity
    cash = 0.
    tickets = 0
    for m in range(o.exit,390):
        last = match(bars, day, m, remaining, False, worst)
        if last is None:
            continue
        _, credit, _ = economics(last.quantity, first.fill, last.fill, BASE, True)
        tickets += 1
        cash += credit
        remaining -= last.quantity
        if not remaining:
            break
    if remaining:
        # Administrative valuation for an unresolved position. This never
        # counts as a sale in the reported share execution and residuals.
        proxy = Fill(first.fill.price*.95, 23400)
        _, credit, _ = economics(remaining, first.fill, proxy, BASE, True)
        cash += credit
    result.update(bought=first.quantity, sold=first.quantity-remaining,
                  residual=remaining, exit_tickets=tickets, debit=debit,
                  proceeds=cash, pnl=cash-debit, deployed=first.quantity*first.fill.price)
    return result


def participate(book, orders, start, end, worst=False):
    pool = defaultdict(list)
    for o in orders:
        if pd.Timestamp(start)<=book.cal.dates[o.day]<=pd.Timestamp(end):
            pool[o.day].append(o)
    money = equity = START
    pending = defaultdict(float)
    accounts, journal = [], []
    dates = book.cal.dates
    for i in np.flatnonzero((dates>=start)&(dates<=end)):
        day = dates[i]
        for due in list(pending):
            if due<=day:
                money += pending.pop(due)
        assert abs(equity-money-sum(pending.values()))<1e-5
        cash_at_open = money
        assert len(pool[i])<=3
        pnl = 0.
        fills = 0
        for o in pool[i]:
            record = execute(book,o,cash_at_open/3,worst)
            journal.append(dict(date=day, **record))
            pnl += record["pnl"]
            money -= record["debit"]
            if record["bought"]:
                fills += 1
                pending[settle(day)] += record["proceeds"]
        accounts.append(dict(date=day,ret=pnl/equity,pnl=pnl,fills=fills))
        equity += pnl
        assert money>=-1e-6 and abs(equity-money-sum(pending.values()))<1e-5
    return pd.DataFrame(accounts).set_index("date"),pd.DataFrame(journal)


def report(key, book, orders, start, end, folder=OUT):
    rows = []
    histories, parts = [], []
    baseline = pd.read_csv(f".cache/ledgers/{key}_holdout_trades.csv", parse_dates=["date"])
    for case in ("ohlc4","adverse"):
        d,t = participate(book,orders,start,end,case=="adverse")
        bought = t.bought.gt(0)
        short = t.bought.lt(t.requested)
        unresolved = t.residual.gt(0)
        rows.append(dict(rule=key,pricing=case,requested_orders=len(t),trades=bought.sum(),
                         zero_buys=(~bought).sum(),partial_buys=(bought & short).sum(),
                         buy_share_fill_pct=100*t.bought.sum()/t.requested.sum(),
                         multislice_sales=(t.exit_tickets>1).sum(), unresolved_exits=unresolved.sum(),
                         residual_shares=t.residual.sum(),net_usd=t.pnl.sum(),
                         net_bp_vw=t.pnl.sum()/t.deployed.sum()*1e4,
                         **performance(d.ret)))
        histories.append(d.reset_index().assign(rule=key,pricing=case))
        paired = t.merge(baseline[["date","symbol","pnl"]],on=["date","symbol"],
                         how="outer",suffixes=("", "_base"),validate="one_to_one")
        split = np.select([paired.requested.isna(),paired.bought.eq(0),paired.bought.lt(paired.requested)],
                          ["not_requested","unfilled","partial"],default="full")
        for group, subset in paired.groupby(split):
            parts.append(dict(rule=key,pricing=case,group=group,n=len(subset),
                              profit_base_usd=subset.pnl_base.sum(),profit_capped_usd=subset.pnl.sum()))
        symbol_pnl = paired.groupby("symbol").pnl.sum()
        rows[-1].update(best_symbol=symbol_pnl.idxmax(), best_symbol_usd=symbol_pnl.max(),
                        other_symbols_usd=symbol_pnl.sum()-symbol_pnl.max())
        t.to_csv(f".cache/ledgers/{key}_participation_{case}.csv",index=False)
    pd.DataFrame(parts).to_csv(folder/f"{key}_participation_groups.csv",index=False,float_format="%.8g")
    pd.DataFrame(rows).to_csv(folder/f"{key}_participation.csv",index=False,float_format="%.8g")
    pd.concat(histories).to_csv(folder/f"{key}_participation_daily.csv",index=False,float_format="%.12g")
    return rows


if __name__ == "__main__":
    cal, bars, _ = stock_history()
    panel_book = MinuteBook(cal,bars)
    report("C.X", panel_book, panel(panel_book)["C.X"], *SPLIT["C"][-1])
