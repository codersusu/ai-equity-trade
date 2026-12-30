"""Point-in-time stock selection. Operates on one current month plus lags.

The pricing columns used for simulated fills are joined after signal ranking.
The price archive's symbol list defines storage only. Both issuer and S&P
eligibility are reconstructed on the decision day.
"""
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

import numpy as np
import pandas as pd

from bars import MONTHLY, MONTHS, calendar
from issuers import load_issuers, old_pool
from ledger import CAL, Observation, Plan, PrintPair
from notices import calendar_checks
from pools import FUNDS

STOCKS = ["X.65", "X.sp", "X.100", "X.sec", "X.ex",
          "N.up", "N.down", "N.break", "N.eps", "N.buy", "P.add", "P.drop"]
DATES = CAL.dates
EARLY = ["o0", "c4", "h5", "c14", "cap15"]
LATE = ["c3", "c329", "c359", "cap4", "cap330", "cap360"]
OLD = set(old_pool())


def records(month, kind):
    table = pd.read_parquet(MONTHLY/f"{month}-{kind}.parquet")
    table["i"] = DATES.get_indexer(calendar(month).dates)[table.pop("day").to_numpy()]
    if (table.i < 0).any():
        raise ValueError(f"{month} sessions")
    return table


@lru_cache(maxsize=3)
def day_records(month):
    return records(month, "daily")


def history(month):
    """Include 20 complete days before this month, even across holidays."""
    j = MONTHS.index(month)
    now = DATES.get_indexer(calendar(month).dates)
    now = now[CAL.full[now]]
    lag = np.flatnonzero(CAL.full[:now[0]])[-20:]
    block = [day_records(m) for m in MONTHS[max(0, j-2):j+1]]
    data = pd.concat(block, ignore_index=True)
    data = data[data.i >= lag[0]].copy()
    keep = np.r_[lag, now]
    assert set(data.i.unique()).issubset(keep)
    data.loc[data.minutes < 300, "dollars"] = np.nan
    return data, keep, now


def rolling_med(arr):
    return pd.DataFrame(arr).shift().rolling(20, min_periods=16).median().to_numpy()


def levels(data, past, names, field):
    keys = names.get_indexer(data.symbol)
    t = np.searchsorted(past, data.i)
    valid = keys >= 0
    values = np.full((len(past), len(names)), np.nan)
    values[t[valid], keys[valid]] = data[field].to_numpy()[valid]
    return values


def group_code(sic):
    sic = int(sic)
    if sic <= 0:
        return "Unknown"
    n = sic//100
    if n <= 9:
        return "Agriculture"
    if n <= 14:
        return "Mining"
    if n <= 17:
        return "Construction"
    if n <= 39:
        return "Manufacturing"
    if n <= 49:
        return "Transport_communications_utilities"
    if n <= 51:
        return "Wholesale"
    if n <= 59:
        return "Retail"
    if n <= 67:
        return "Finance_real_estate"
    if n <= 89:
        return "Services"
    return "Other"


def choose(table, mask, score):
    candidates = table.loc[mask, ["i", "symbol"]].copy()
    candidates["score"] = score[mask]
    candidates = candidates.sort_values(["i", "score", "symbol"], ascending=[True, False, True])
    return candidates.groupby("i", sort=False).head(3)


@dataclass
class Panel:
    info: pd.DataFrame
    prints: pd.DataFrame
    flow_info: pd.DataFrame
    flow_prices: pd.DataFrame
    stats: pd.DataFrame
    events: pd.DataFrame

    def observe(self, p, late):
        row = self.prints.loc[(p.day, p.symbol)]
        enter = p.entry+4*late
        leave = p.exit+2*late
        src = row if p.entry == 16 else self.flow_prices.loc[(p.day, p.symbol)]
        return PrintPair(src[f"o{enter}"], src[f"v{enter}"], row[f"x{leave}"],
                         row[f"v{leave}"], int(row[f"t{leave}"]))


def prepare_month(month, issuers):
    data, past, days = history(month)
    market = issuers.members
    wide = pd.Index(sorted((set(issuers.identity.symbols) | set(market.columns) | OLD)-set(FUNDS)))
    spid = wide.get_indexer(market.columns)
    assert (spid >= 0).all()
    active = market.values[past]
    known, sector = issuers.identity.grid(wide, days)
    sec_active = (known > 0) & (sector > 0)
    # A missing CURRENT open can never demote a stock in the L ranking.
    traded = levels(data, past, wide, "dollars")
    liquidity = rolling_med(traded)[-len(days):]
    eligible = (liquidity >= 20e6) & sec_active
    current = np.zeros_like(eligible)
    current[:, spid] = active[-len(days):]
    ranks = pd.DataFrame(np.where(current & (liquidity >= 20e6), liquidity, np.nan))
    liquid100 = ranks.rank(axis=1, ascending=False, method="first").values <= 100
    dv = levels(data, past, wide, "dv15")
    typ = rolling_med(dv)[-len(days):]
    typ_sp = rolling_med(np.where(active, dv[:, spid], np.nan))[-len(days):]
    closes = levels(data, past, wide, "close")
    open_observed = np.isfinite(dv[-len(days):])
    stats = pd.DataFrame(dict(i=days, sp=current.sum(1), sp_early=(current & open_observed).sum(1),
        sp_liquid=liquid100.sum(1), identity=(known > 0).sum(1), recent_report=sec_active.sum(1),
        sec_liquid=eligible.sum(1), ex_liquid=(eligible & ~current).sum(1),
        sec_early=(eligible & open_observed).sum(1), ex_early=(eligible & ~current & open_observed).sum(1)))
    archive = records(month, "opening")
    archive = archive[archive.symbol.isin(wide)].set_index(["i", "symbol"], verify_integrity=True)
    df = archive[EARLY].reset_index()
    a, b = np.searchsorted(days, df.i), wide.get_indexer(df.symbol)
    assert np.all(days[a] == df.i.values)
    df["sp"] = current[a, b]
    df["sp100"] = liquid100[a, b]
    df["known"] = known[a, b]
    df["sic"] = sector[a, b]
    df["liquidity"] = liquidity[a, b]
    df["large"] = eligible[a, b]
    df["prior"] = np.where(CAL.full[df.i.to_numpy()-1], closes[a+len(past)-len(days)-1, b], np.nan)
    window = dv[-len(days):][a, b]
    df["dv15"] = window
    df["rv"] = window/typ[a, b]
    which = market.columns.get_indexer(df.symbol)
    df["rv_sp"] = np.where(which >= 0, window/typ_sp[a, which], np.nan)
    df["gap"] = df.o0/df.prior-1
    df["early"] = df.c14/df.o0-1
    df["breakout"] = (df.c4 > df.o0) & (df.c14 > df.h5)
    df["floor"] = (df.c14 >= 10) & (df.cap15 >= 1)
    df["rich"] = df.floor & (df.dv15 >= 500_000)
    df["sec"] = df.rich & df.large
    e = issuers.events
    events = e[e.i.isin(days)].copy()
    for kind in ["results", "eps", "buy"]:
        part = events[events.kind == kind][["i", "symbol", "cik", "accession", "score"]]
        z = part.rename(columns={"accession": kind, "score": kind+"_score"})
        df = df.merge(z, how="left", on=["i", "symbol"], validate="1:1", sort=False)
        found = df[kind].notna()
        assert (df.loc[found, "cik"] == df.loc[found, "known"]).all()
        df = df.drop(columns=["cik"])
    flow = records(month, "flow").set_index(["i", "symbol"], verify_integrity=True)
    flow_info = flow[LATE].reset_index().merge(
        df[["i", "symbol", "liquidity", "sic"]], how="inner", on=["i", "symbol"], validate="1:1")
    return Panel(df, archive, flow_info, flow, stats, events)


def masks(df):
    notice = df.results.notna()
    shock = df.sec & df.early.gt(0) & df.rv.ge(2)
    trend = df.sec & df.breakout & df.rv.ge(2)
    up = shock & df.gap.between(.02, .20)
    down = shock & df.gap.between(-.20, -.02)
    return {
        "X.65": (df.symbol.isin(OLD) & df.floor & df.breakout & df.rv.ge(2), df.rv),
        "X.sp": (df.sp & df.floor & df.breakout & df.rv_sp.ge(2), df.rv_sp),
        "X.100": (df.sp100 & df.rich & df.breakout & df.rv_sp.ge(2), df.rv_sp),
        "X.sec": (trend, df.rv), "X.ex": (trend & ~df.sp, df.rv),
        "N.up": (up & notice, df.rv), "N.down": (down & notice, df.rv),
        "N.break": (trend & notice, df.rv),
        "N.eps": (df.sec & df.eps.notna(), df.eps_score),
        "N.buy": (df.sec & df.buy.notna(), df.buy_score),
        "peer.up": (up & ~notice, df.rv), "peer.down": (down & ~notice, df.rv),
        "peer.break": (trend & ~notice, df.rv),
    }


def decision(df, j, score, rule):
    name = rule.split(".")[-1]
    field = name if name in {"eps", "buy"} else "results"
    event = df.at[j, field] if rule.startswith("N.") else ""
    return Plan(int(df.at[j, "i"]), df.at[j, "symbol"], 15, 16, 385, df.at[j, "c14"],
                int(df.at[j, "cap15"]), float(score), group_code(df.at[j, "sic"]),
                str(event), df.at[j, "liquidity"])


def opening_plans(panel):
    df = panel.info
    results = {}
    diagnostics = []
    for rule, (keep, scores) in masks(df).items():
        picked = choose(df, keep, scores)
        results[rule] = [decision(df, j, val, rule) for j, val in picked.score.items()]
        diagnostics.append(dict(rule=rule, candidates=int(keep.sum()), selected=len(picked),
                                nonmember=int((~df.loc[picked.index, "sp"]).sum()),
                                event_202=int(df.loc[picked.index, "results"].notna().sum())))
    return results, diagnostics


def notice_calendar():
    index = calendar_checks()[0]
    index["i"] = DATES.get_indexer(pd.to_datetime(
        index.flow_date.where(index.side.eq("add"), index.effective_open)))
    assert (index.i >= 0).all()
    return index


def notice_plans(panel, index):
    result = {}
    logs = []
    for side, k in [("add", 330), ("drop", 4)]:
        rule = "P."+side
        table = index[index.side.eq(side)].merge(panel.flow_info, on=["i", "symbol"],
                                                how="left", validate="1:1")
        price, cap = f"c{k-1}", f"cap{k}"
        keep = (CAL.full[table.i.to_numpy(dtype=int)] & table[price].ge(10) &
                table[cap].ge(1) & table.liquidity.ge(20e6))
        picked = choose(table, keep, table.liquidity)
        result[rule] = [Plan(int(table.at[j, "i"]), table.at[j, "symbol"], k, k+1, 385,
                             table.at[j, price], int(table.at[j, cap]), float(liq),
                             group_code(table.at[j, "sic"]), str(table.at[j, "source_row"]), liq)
                        for j, liq in picked.score.items()]
        table["eligible"] = keep
        table["selected"] = table.index.isin(picked.index)
        table["has_reference"] = table[price].notna()
        logs.append(table[["i", "symbol", "side", "source_row", "has_reference",
                           "eligible", "selected"]])
    return result, pd.concat(logs, ignore_index=True)


def inspect_events(panel):
    audit = panel.events[["kind", "i", "symbol"]].merge(
        panel.info[["i", "symbol", "sec", "rich", "sp"]], how="left",
        on=["i", "symbol"], validate="m:1")
    return audit.groupby("kind").agg(mapped=("i", "size"), rich=("rich", "sum"),
                                      liquid_and_rich=("sec", "sum")).reset_index()


def observe_month(panel, plans):
    return {name: [Observation(p, panel.observe(p, False), panel.observe(p, True))
                   for p in items] for name, items in plans.items()}


def build(end_date, observer=None):
    info = load_issuers(end_date)
    schedule = notice_calendar()
    combined, audit = defaultdict(list), defaultdict(list)
    for month in MONTHS[1:]:
        if month > str(pd.Period(end_date, freq="M")):
            break
        panel = prepare_month(month, info)
        now = DATES.get_indexer(calendar(month).dates)
        subset = schedule[schedule.i.isin(now)]
        early, diag = opening_plans(panel)
        late, changes = notice_plans(panel, subset)
        plans = {**early, **late}
        if observer:
            observer(month, panel, plans, audit)
        for k, items in observe_month(panel, plans).items():
            combined[k].extend(items)
        for name, df in {"universe": panel.stats, "stock_counts": pd.DataFrame(diag),
                         "event_counts": inspect_events(panel), "changes": changes}.items():
            audit[name].append(df.assign(month=month))
        if month.endswith("-12"):
            print("stock signals through", month, flush=True)
    audit["mapping"] = [info.coverage]
    return dict(combined), {k: pd.concat(v, ignore_index=True) for k, v in audit.items()}
