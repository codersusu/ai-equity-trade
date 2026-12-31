"""Backward transport to 2012–14, conditional on a successful 2015 replay.

Alternative implementation of 18 frozen schedules. Read only the calendar,
earlier SEC reports, historical member files and compact bars. The three
newest and three oldest return samples are never pooled for admission.
"""
import argparse
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd

from earlier_io import FORMS, OLD, REPORTS, directory, run as check_sources
from account import settle
from bars import calendar
from cycle import turn
from inputs import CACHE, sp_inputs
import insiders
import fundamentals
from issuers import Identity, old_pool, ownership_availability, statement_availability
from ledger import CASES, ETF_CLASS, Observation, PrintPair, replay_days, slots_for
from market import sessions
from panels import read_panel
from pools import EQUITY, GROUPS, FUNDS
from release_check import headers
from scoring import OUT, evaluate, infer, publish, risk_diagnostics
from stock_rules import group_code

TICKERS = sorted(EQUITY)
BREADTH = {f"B.{n}": sorted(EQUITY[:n]) for n in (3, 12, 30, 39)}
CYCLE = {"M.QQQ": ["QQQ"], **{f"M.{k}": sorted(v) for k, v in GROUPS.items() if k != "reference"}}
SHARES = ("X.65", "X.sp", "X.100", "X.sec", "X.ex", "N.up", "N.down", "N.break")
SENSITIVE = ("X.sec", "X.ex", "N.up", "N.down", "N.break")
RULES = sorted([*BREADTH, *CYCLE, *SHARES])
assert len(RULES) == 18


class Order(NamedTuple):
    day: int
    symbol: str
    decide: int
    entry: int
    exit: int
    reference: float
    cap: int
    score: float
    group: str
    event: str
    liquidity: float


def links(end):
    rows = []
    for q in FORMS+insiders.QTRS:
        if q > str(pd.Period(end, freq="Q")).lower():
            break
        if q not in insiders.QTRS and end.startswith("2015"):
            # 2015 calibration uses the original eligibility source exactly.
            continue
        file = (OLD if q in FORMS else insiders.DEST)/f"{q}-links.csv.gz"
        x = pd.read_csv(file, keep_default_na=False, parse_dates=["date"])
        rows.append(ownership_availability(x) if q not in FORMS else x)
    return pd.concat(rows, ignore_index=True)


def filings(end):
    rows = []
    for q in REPORTS+fundamentals.QTRS:
        if q > str(pd.Period(end, freq="Q")).lower():
            break
        if q in REPORTS and end.startswith("2015"):
            continue
        file = (OLD if q in REPORTS else fundamentals.DEST)/f"{q}-data.csv.gz"
        x = pd.read_csv(file, keep_default_na=False, dtype={"filed": str})
        rows.append(statement_availability(x))
    y = pd.concat(rows, ignore_index=True)
    assert y.accession.is_unique
    y["sic"] = pd.to_numeric(y.sic, errors="coerce")
    return y


def eligible(identity, names, when, lag=0):
    """Lag only the visibility date of 3/4/5. Hold all age limits fixed."""
    sid = (identity.symbols.get_indexer(names)+1)[None, :]
    d = when[:, None]
    issuer, at = identity.forward.prior(sid, d-lag, 180-lag)
    reverse, _ = identity.reverse.prior(issuer, d-lag, 180-lag)
    recent = d-identity.support[at] <= 365
    found = np.where((sid > 0) & (sid == reverse) & recent, issuer, 0)
    sic, _ = identity.rpt.prior(found, d, 185)
    return found, sic


def members(days):
    intervals, transitions = sp_inputs()
    t = pd.read_csv(intervals, keep_default_na=False)
    m = pd.DataFrame(False, index=days, columns=sorted(t.ticker.unique()))
    for r in t.itertuples():
        active = (days >= r.start_date) & (days < (r.end_date or "2100-01-01"))
        assert not m.loc[active, r.ticker].any()
        m.loc[active, r.ticker] = True
    b = pd.read_csv(transitions, parse_dates=["date"], keep_default_na=False).sort_values("date")
    p = b.date.searchsorted(days, side="right")-1
    assert (p >= 0).all()
    sets = [set(x.split(",")) for x in b.tickers]
    assert all(sets[k] == set(m.columns[m.values[j]]) for j, k in enumerate(p))
    return m.loc[:, m.any(axis=0)]


def announcements(cal):
    source = headers()
    cut = cal.dates+pd.Timedelta(hours=9, minutes=15)
    x = source[source.reported_et.between(cal.dates[0]+pd.Timedelta(hours=16), cut[-1])].copy()
    i = cut.searchsorted(x.reported_et)
    assert i.min() > 0
    x["i"] = i
    keep = x.reported_et.ge(cal.dates[i-1]+pd.Timedelta(hours=16)) & cal.full[i-1] & cal.full[i]
    return x.loc[keep].sort_values("accession").drop_duplicates(["i", "cik"])


def read(cal, month, group):
    data = pd.read_parquet(directory(month)/f"{month}-{group}.parquet")
    idx = cal.dates.get_indexer(calendar(month).dates)
    assert np.all(idx >= 0)
    data["i"] = idx[data.day.to_numpy()]
    return data.drop(columns=["day"])


def fund_marks(opened, close, volume, enter, leave):
    while leave < 390 and not np.isfinite(opened[leave]):
        leave += 1
    if leave == 390:
        known = np.flatnonzero(np.isfinite(close))
        return PrintPair(opened[enter], volume[enter], close[known[-1]], np.nan, leave)
    return PrintPair(opened[enter], volume[enter], opened[leave], volume[leave], leave)


def fund_day(result, i, cube, is_turn):
    prices, volume, opening = cube[1], cube[2], cube[0]
    changes = prices[:, 59]/prices[:, 0]-1

    def add(rule, symbol, minute, end, score):
        j = TICKERS.index(symbol)
        ref = prices[j, minute-1]
        if not np.isfinite(ref):
            return
        cap = int(.01*np.nansum(volume[j, max(minute-5, 0):minute]))
        intent = Order(i, symbol, minute, minute+1, end, ref, cap, score, ETF_CLASS[symbol], "", np.nan)
        pairs = [fund_marks(opening[j], prices[j], volume[j], minute+1+4*k, end+2*k) for k in (0, 1)]
        result[rule].append(Observation(intent, *pairs))

    if all(changes[TICKERS.index(s)] > 0 for s in BREADTH["B.3"]):
        for name, group in BREADTH.items():
            candidates = [(s, changes[TICKERS.index(s)]) for s in group if np.isfinite(changes[TICKERS.index(s)])]
            strongest, score = max(candidates, key=lambda a: a[1])
            add(name, strongest, 60, 386, score)
    if is_turn:
        for name, group in CYCLE.items():
            for s in group:
                add(name, s, 4, 385, 0.)


def funds(cal, month, ids, result, cycle):
    frame = read(cal, month, "funds")
    x = frame[frame.symbol.isin(TICKERS)]
    data = np.full((len(ids), 3, len(TICKERS), 390), np.nan)
    slots = np.searchsorted(ids, x.i)
    assert np.all(ids[slots] == x.i)
    symbols = pd.Index(TICKERS).get_indexer(x.symbol)
    for k, field in enumerate(["open", "close", "volume"]):
        data[slots, k, symbols, x.minute.to_numpy()] = x[field].to_numpy()
    for i, cube in zip(ids, data, strict=True):
        fund_day(result, i, cube, cycle[i])
    return np.isfinite(data[:, 1, :, [0, 59]]).all(axis=0).sum(axis=1)


def lagged(x, keep, names, column):
    wide = x.pivot(index="i", columns="symbol", values=column).reindex(index=keep, columns=names)
    return wide.shift(1).rolling(20, min_periods=16).median().to_numpy()


def morning(cal, month, ids, past, names, member, opening):
    tail = np.flatnonzero(cal.full[:ids[0]])[-20:]
    assert len(tail) == 20
    keep = np.r_[tail, ids]
    marks = past.loc[past.i.isin(keep) & past.symbol.isin(names)].copy()
    sp = member.values
    j = member.columns.get_indexer(marks.symbol)
    marks["sp"] = (j >= 0) & sp[marks.i.values, j]
    now = marks[marks.i.isin(ids)][["i", "symbol", "dv15", "sp"]]
    grid = opening.merge(now, on=["i", "symbol"], how="inner", validate="1:1")
    a, b = np.searchsorted(ids, grid.i), names.get_indexer(grid.symbol)
    u = a+len(tail)
    med = lagged(marks, keep, names, "dv15")
    grid["rv"] = grid.dv15/med[u, b]
    marks["index_dv"] = marks.dv15.where(marks.sp)
    index_ref = lagged(marks[marks.sp], keep, member.columns, "index_dv")
    m = member.columns.get_indexer(grid.symbol)
    grid["rv_sp"] = np.where(m >= 0, grid.dv15/index_ref[u, m], np.nan)
    marks.loc[marks.minutes < 300, "dollars"] = np.nan
    lags = lagged(marks, keep, names, "dollars")[len(tail):]
    grid["liquidity"] = lags[a, b]
    membership = member.iloc[ids].reindex(columns=names, fill_value=False).to_numpy()
    ranking = pd.DataFrame(np.where(membership & (lags >= 20e6), lags, np.nan))
    grid["top"] = ranking.rank(axis=1, ascending=False, method="first").values[a, b] <= 100
    prior = marks[["i", "symbol", "close"]].copy()
    prior["i"] += 1
    grid = grid.merge(prior, on=["i", "symbol"], how="left", validate="1:1", sort=False)
    grid["gap"] = grid.o0/grid.close-1
    grid["floor"] = grid.c14.ge(10.) & grid.cap15.ge(1.)
    grid["rich"] = grid.floor & grid.dv15.ge(500000.)
    grid["breakout"] = grid.c4.gt(grid.o0) & grid.c14.gt(grid.h5)
    return grid, a, b


def select_early(g, result, lagged_only):
    strong = g.sec & g.rv.ge(2)
    notice = g.accession.notna()
    up = strong & notice & g.c14.gt(g.o0)
    picks = {
        "N.up": up & g.gap.between(.02, .20),
        "N.down": up & g.gap.between(-.20, -.02),
        "N.break": strong & notice & g.breakout,
        "X.sec": strong & g.breakout,
        "X.ex": strong & g.breakout & ~g.sp}
    if not lagged_only:
        picks["X.65"] = g.floor & g.symbol.isin(old_pool()) & g.rv.ge(2) & g.breakout
        picks["X.sp"] = g.floor & g.sp & g.rv_sp.ge(2) & g.breakout
        picks["X.100"] = g.rich & g.top & g.rv_sp.ge(2) & g.breakout
    for name, mask in picks.items():
        score = "rv_sp" if name in ("X.sp", "X.100") else "rv"
        options = g[mask].sort_values(["i", score, "symbol"], ascending=[True, False, True])
        for z in options.groupby("i").head(3).itertuples():
            event = z.accession if name.startswith("N.") else ""
            plan = Order(z.i, z.symbol, 15, 16, 385, z.c14, int(z.cap15),
                         getattr(z, score), group_code(z.sic), event, z.liquidity)
            a = PrintPair(z.o16, z.v16, z.x385, z.v385, z.t385)
            b = PrintPair(z.o20, z.v20, z.x387, z.v387, z.t387)
            result[name].append(Observation(plan, a, b))


def build(years):
    end = f"{years[-1]}-12-31"
    cal = sessions(f"{years[0]-1}-12-01", end)
    dates = cal.dates
    ordinary = dates.to_numpy("datetime64[D]").astype("i8")
    identity = Identity(links(end), filings(end))
    events = announcements(cal)
    history = members(dates)
    names = pd.Index(sorted((set(identity.symbols) | set(history.columns) | set(old_pool()))-set(FUNDS)))
    cycle = turn(dates)
    months = dates.to_period("M").astype(str)
    memory = [read(cal, months[0], "daily")]
    main, lag = {k: [] for k in RULES}, {k: [] for k in SENSITIVE}
    details = []
    for month in months.unique()[1:]:
        ids = np.flatnonzero((months == month) & cal.full)
        count = funds(cal, month, ids, main, cycle)
        assert count.shape == ids.shape
        memory = memory[-2:]+[read(cal, month, "daily")]
        past = pd.concat(memory, ignore_index=True)
        opening = read(cal, month, "opening")
        grid, a, b = morning(cal, month, ids, past, names, history, opening)
        docs = events.loc[events.i.isin(ids), ["i", "cik", "accession"]]
        for offset, result in [(0, main), (7, lag)]:
            if offset and years == [2015]:
                continue
            mapped, sic = eligible(identity, names, ordinary[ids], offset)
            valid = (sic > 0) & (mapped > 0)
            g = grid.assign(cik=mapped[a, b], sic=sic[a, b])
            g["sec"] = g.rich & g.liquidity.ge(20e6) & valid[a, b]
            g = g.merge(docs, how="left", on=["i", "cik"], validate="m:1")
            select_early(g, result, offset > 0)
            details.append(dict(month=month, lag=offset, full=len(ids), breadth_complete=(count == 39).sum(),
                     median_funds=np.median(count), index_cells=history.values[ids].sum(),
                     asof_cells=valid.sum(), eligible=g.sec.sum(), filings=len(docs),
                     news_matched=(g.sec & g.accession.notna()).sum(), issuers=g[g.sec].cik.nunique()))
        if month.endswith("-12"):
            print("Earlier clocks through", month, flush=True)
    return cal, main, lag, pd.DataFrame(details)


def simulate(cal, plans):
    dates = cal.dates
    work = np.flatnonzero(dates.year > dates[0].year)
    payments = {h: dates.searchsorted([settle(d, h) for d in dates]) for h in (True, False)}
    for name in sorted(plans):
        for case in CASES:
            book = replay_days(plans[name], slots_for(name), case, dates, work, payments[case == "historical"])
            yield name, case, book


def check_2015(root):
    cal, source, _, _ = build([2015])
    primary = read_panel(CACHE/"runs/validate/primary.parquet")
    folder = root/"validate/develop"
    trades = pd.read_csv(folder/"trades.csv.gz", keep_default_na=False, dtype={"event": str}, low_memory=False)
    daily = pd.read_csv(folder/"daily.csv.gz", float_precision="round_trip", parse_dates=["date"]).set_index("date")
    daily = daily.loc["2015"]
    trades = trades[trades.date.str.startswith("2015-")]
    counts = []
    for key in RULES:
        # The calendar origins are both December 2014.
        first = cal.dates.searchsorted(pd.Timestamp("2015-01-01"))
        official = [x for x in primary[key] if first <= x.plan.day < len(cal.dates)]
        assert len(source[key]) == len(official), key
        for obs, target in zip(source[key], official, strict=True):
            for field in ("symbol", "entry", "exit", "day", "decide", "cap", "event", "group"):
                assert getattr(obs.plan, field) == getattr(target.plan, field), (key, field, obs.plan)
            for field in ("score", "reference", "liquidity"):
                np.testing.assert_allclose(getattr(obs.plan, field), getattr(target.plan, field), rtol=1e-12)
            for a, b in [(obs.base, target.base), (obs.late, target.late)]:
                for field in ("buy", "sell", "buy_volume", "sell_volume", "sold"):
                    np.testing.assert_equal(getattr(a, field), getattr(b, field))
    for name, case, book in simulate(cal, source):
        published = daily[f"{name}/{case}"]
        assert published.index.equals(book.daily.index)
        np.testing.assert_allclose(published, book.daily.ret, atol=1e-14, rtol=0.)
        if case == "base":
            t = trades[trades.rule.eq(name)]
            assert list(zip(t.date, t.symbol, t.qty, strict=True)) == list(
                zip(book.trades.date.dt.strftime("%Y-%m-%d"), book.trades.symbol, book.trades.qty, strict=True))
            counts.append(dict(rule=name, decisions=len(source[name]), trades=len(t), dates=len(published),
                               scenarios=len(CASES), exact_selections=1, exact_fills=1))
    publish(pd.DataFrame(counts), root/"test/earlier_replay.csv")
    print("2015 confirmed", len(counts), "schedules", len(CASES), "execution cases", flush=True)


def evaluate_history(root):
    check_sources()
    cal, main, lag, facts = build([2012, 2013, 2014])
    dest = root/"test"
    publish(facts, dest/"earlier_coverage.csv")
    daily, base, trades, failed, report, years = {}, {}, [], [], [], []
    for shift, study in [(0, main), (7, lag)]:
        for name, case, book in simulate(cal, study):
            labels = dict(rule=name, lag=shift)
            daily[f"{name}/{shift}/{case}"] = book.daily.ret
            report.append(dict(**labels, scenario=case, **evaluate(book)))
            if case == "base":
                if shift == 0:
                    base[name] = book.daily.ret
                trades.append(book.trades.drop(columns=["notional", "liquidity", "score"]).assign(**labels))
                failed.append(book.missed.assign(**labels))
                years.extend([{**labels, **v} for v in risk_diagnostics(book, {})])
    publish(pd.DataFrame(daily).reset_index(names="date"), dest/"earlier_daily.csv.gz", precision="%.16g")
    publish(pd.DataFrame(report), dest/"earlier_summary.csv", precision="%.14g")
    publish(pd.concat(trades, ignore_index=True), dest/"earlier_trades.csv.gz", precision="%.12g")
    publish(pd.concat([z for z in failed if len(z)] or failed[:1], ignore_index=True), dest/"earlier_missed.csv")
    publish(pd.DataFrame(years), dest/"earlier_years.csv")
    publish(infer(base, "earlier"), dest/"earlier_inference.csv", precision="%.14g")


def run(root=OUT, audit_only=False):
    check_2015(root)
    if not audit_only:
        evaluate_history(root)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--audit-only", action="store_true")
    run(**vars(cli.parse_args()))
