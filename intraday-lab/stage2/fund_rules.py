"""ETF breadth, calendar, volatility bands and low-frequency decisions."""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from bars import MONTHLY, MONTHS, calendar
from ledger import CAL, ETF_CLASS, Plan, PrintPair, prepare
from notices import calendar_checks
from pools import EQUITY, FUNDS, GROUPS, all_daily
from cycle import turn
from market import Bars, FIELDS
from signals import band


@dataclass
class FundPanel:
    end: int
    quotes: dict
    previous: dict
    total: dict
    quality: pd.DataFrame

    def observe(self, p, late):
        b = self.quotes[p.symbol]
        i, m, n = p.day, p.entry+4*late, p.exit+2*late
        buy, v1 = b.open[i, m], b.volume[i, m]
        while n < 390 and not np.isfinite(b.open[i, n]):
            n += 1
        if n == 390:
            past = b.close[i]
            last = np.flatnonzero(np.isfinite(past))
            return PrintPair(buy, v1, past[last[-1]] if len(last) else np.nan, np.nan, n)
        return PrintPair(buy, v1, b.open[i, n], b.volume[i, n], n)


def load_bars(end):
    """Expand only funds, not the full equity archive."""
    days = CAL.dates[:end]
    matrix = np.full((len(FIELDS), len(FUNDS), end, 390), np.nan)
    f = pd.Index(FUNDS)
    for month in MONTHS:
        if month > str(days[-1].to_period("M")):
            break
        table = pd.read_parquet(MONTHLY/f"{month}-funds.parquet")
        k = f.get_indexer(table.symbol)
        d = days.get_indexer(calendar(month).dates)[table.day.to_numpy()]
        m = table.minute.to_numpy()
        if (k < 0).any() or (d < 0).any():
            raise ValueError(f"{month} incomplete at boundary")
        for j, field in enumerate(FIELDS):
            matrix[j, k, d, m] = table[field].to_numpy()
    return {s: Bars(*matrix[:, j]) for j, s in enumerate(FUNDS)}


def prior_levels(b, q):
    """Only dividend fractions from daily data enter the intraday anchor.

    Use prior RTH close in actual tape units. Avoid carrying an anchor over
    a split or a day whose final regular minute was not observed.
    """
    prior = pd.Series(b.close[:, 389], index=q.index).shift()
    factor = 1-q.dividend/q.close.shift()
    previous = (prior*factor).where(q.split.eq(1))
    total = (q.close+q.dividend)/q.close.shift()-1
    return previous.to_numpy(), total.to_numpy()


def audit_prices(s, b, q, actions):
    # Reconstruct the historical price scale using corporate actions only
    # for QA. Never pass this ex-post multiplier into a signal or order.
    # IWF split 4:1 on 2026-04-29, after the freeze horizon.
    # This file's daily levels (also historical ones) already reflect it.
    # Only the QA price comparison explicitly restores that unit.
    scale = (actions.split.iloc[::-1].cumprod().iloc[::-1]/actions.split).reindex(q.index)
    if s == "IWF":
        scale *= 4.
    tape = pd.Series(b.close[:, 389], index=q.index)
    count = np.isfinite(b.open).sum(1)
    delta = (tape/(q.close*scale)-1).abs()*1e4
    first = pd.Series(b.open[:, 0], index=q.index)
    early = (first/(q.open*scale)-1).abs()*1e4
    rows = []
    for year in sorted(set(q.index.year)):
        mask = (q.index.year == year) & CAL.full[:len(q)]
        err = delta[mask]
        rows.append(dict(symbol=s, group=ETF_CLASS[s], year=year, full=int(mask.sum()),
                         any_bar=int((count[mask] > 0).sum()), valid_minutes=int(count[mask].sum()),
                         close_pairs=int(err.count()), median_close_bp=err.median(),
                         p95_close_bp=err.quantile(.95), gt1pct=int((err > 100).sum()),
                         median_open_bp=early[mask].median(), p95_open_bp=early[mask].quantile(.95),
                         splits=int(q.split[mask].ne(1).sum())))
    return rows


def load_panel(end_date):
    cut = CAL.before(end_date)
    end = len(cut.dates)
    quotes = load_bars(end)
    actions = all_daily()
    previous, total, quality = {}, {}, []
    for s, b in quotes.items():
        daily = actions[s].reindex(cut.dates)
        previous[s], total[s] = prior_levels(b, daily)
        quality.extend(audit_prices(s, b, daily, actions[s]))
    return FundPanel(end, quotes, previous, total, pd.DataFrame(quality))


def make_plan(panel, i, s, k, exit_, score=0., event=""):
    b = panel.quotes[s]
    ref = b.close[i, k-1]
    if not CAL.full[i] or not np.isfinite(ref):
        return None
    cap = int(.01*np.nansum(b.volume[i, max(0, k-5):k]))
    return Plan(int(i), s, int(k), int(k+1), int(exit_), float(ref), cap,
                float(score), ETF_CLASS[s], str(event))


def fixed(panel, s, mask, k, exit_, event=""):
    return [p for i in np.flatnonzero(mask) if (p := make_plan(panel, i, s, k, exit_, event=event))]


def bands(panel, symbol):
    # The first-stage implementation labels outputs SPY. Only its decision
    # clock is used; here both the observations and the trade are the chosen fund.
    b = panel.quotes[symbol]
    cal = CAL.before(CAL.dates[panel.end-1])
    raw = band(cal, b, panel.previous[symbol])
    return [make_plan(panel, p.day, symbol, p.decide, p.exit) for p in raw]


def breadth(panel):
    names = sorted(EQUITY)
    change = np.column_stack([panel.quotes[s].close[:, 59]/panel.quotes[s].close[:, 0]-1
                              for s in names])
    core = [names.index(s) for s in GROUPS["core"]]
    active = (change[:, core] > 0).all(axis=1) & CAL.full[:panel.end]
    result = {}
    choices = []
    for group in ["core", "sector", "style", "industry", "overseas"]:
        choices.extend(GROUPS[group])
        if group == "style":
            continue
        options = sorted(choices)
        ids = [names.index(s) for s in options]
        bucket = result[f"B.{len(options)}"] = []
        for i in np.flatnonzero(active):
            row = change[i, ids]
            j = int(np.nanargmax(row))
            bucket.append(make_plan(panel, i, options[j], 60, 386, row[j]))
    return result, active


def macro(panel, fed, bls):
    dates = CAL.dates[:panel.end]
    b = panel.quotes
    econ = (b["SPY"].close[:, 14] > panel.previous["SPY"]) & (
        b["TLT"].close[:, 14] > panel.previous["TLT"]) & (
        b["QQQ"].close[:, 14] > b["QQQ"].open[:, 0])
    after = np.logical_and.reduce([b[s].close[:, 284] > b[s].close[:, 269]
                                   for s in GROUPS["core"]])
    positive = np.logical_and.reduce([b[s].close[:, 14] > b[s].open[:, 0]
                                      for s in GROUPS["core"]])
    lag = np.r_[np.nan, panel.total["SPY"][:-1]]
    # Detect month-end from the full exchange calendar, not missing prices
    # or the end of the evaluated time slice.
    all_months = CAL.dates.to_period("M")
    final = ~all_months.duplicated(keep="last")[:panel.end]
    periods = dates.to_period("M")

    def relative(s):
        x = pd.Series(panel.total[s], index=dates)
        through = (1+x).groupby(periods).cumprod(skipna=False)
        return through.groupby(periods).shift().to_numpy()-1

    shortfall = relative("SPY")-relative("TLT")
    out = {
        "H.bls": fixed(panel, "QQQ", bls & econ, 15, 385, "bls"),
        "H.fed": fixed(panel, "QQQ", fed & after, 285, 385, "fed"),
        "H.panic": fixed(panel, "SPY", positive & (lag <= -.02), 15, 385, "panic"),
        "P.end": fixed(panel, "SPY", final & (shortfall <= -.02), 330, 385, "end"),
    }
    return out


def fund_plans(panel):
    _, bls, fed = calendar_checks()
    dates = CAL.dates[:panel.end]
    fed = dates.isin(pd.to_datetime(fed.date))
    news = dates.isin(pd.to_datetime(bls.date))
    calendar_mask = turn(dates)
    primary, all_up = breadth(panel)
    primary.update(macro(panel, fed, news))
    single = {}
    for symbol in EQUITY:
        for family, plans in [
                ("B", fixed(panel, symbol, all_up, 60, 386)),
                ("M", fixed(panel, symbol, calendar_mask, 4, 385)),
                ("V", bands(panel, symbol)),
                ("F", fixed(panel, symbol, fed, 4, 260))]:
            single[f"{family}.{symbol}"] = plans
    for family, ref in [("M", "QQQ"), ("V", "SPY"), ("F", "SPY")]:
        primary[f"{family}.{ref}"] = single[f"{family}.{ref}"]
        for group, names in GROUPS.items():
            if group == "reference":
                continue
            flat = [p for s in names for p in single[f"{family}.{s}"]]
            primary[f"{family}.{group}"] = sorted(flat, key=lambda p: (p.day, p.entry, p.symbol))
    assert len(single) == 156 and len(primary) == 26
    return primary, single


def observe_plans(panel, plans):
    return {name: prepare(items, panel.observe) for name, items in plans.items()}
