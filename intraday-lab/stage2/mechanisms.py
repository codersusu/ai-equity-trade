"""Economic controls for the frozen decisions, not additional trading rules.

Compare same-time SPY, prior non-event clocks, and days when an otherwise
similar open also occurred without a matched Item 2.02. Report missing
matches. No causal inference or promotion is attached to these diagnostics.
"""
import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from fund_rules import load_panel
from inputs import CACHE
from ledger import CAL, WINDOWS, replay
from notices import calendar_checks
from panels import read_panel
from scoring import OUT, publish
from stock_rules import records, day_records
from cycle import turn
from stats import compounds

DAYS = CAL.dates
FULL = DAYS[CAL.full]
WINDOWS_USED = ("develop", "validate", "test")
LAGS = np.array([5, 10, 15, 20])


def scope(day):
    for w in WINDOWS_USED:
        start, end = WINDOWS[w]
        if start <= day.strftime("%Y-%m-%d") <= end:
            return w
    return "warmup"


def prior_dates(day):
    i = FULL.searchsorted(day)
    return list(FULL[i-LAGS[i >= LAGS]])


def without(x):
    return float(np.mean(x)) if len(x) else np.nan


def compact(events, keys):
    rows = []
    for key, g in events.groupby(keys, sort=True):
        paired = g.dropna(subset=["rule_bp", "reference_bp"])
        d = paired.rule_bp-paired.reference_bp
        rows.append(dict(**dict(zip(keys, key, strict=True)), events=len(g), matched=len(d),
             matched_days=paired.date.nunique(), mean_rule_bp=paired.rule_bp.mean(),
             mean_reference_bp=paired.reference_bp.mean(), mean_difference_bp=d.mean(),
             median_difference_bp=d.median(), positive_difference_pct=(d > 0).mean()*100,
             median_reference_n=paired.reference_n.median()))
    return pd.DataFrame(rows)


def prior_flow_data(index, horizon):
    """Read only symbol-dates needed in the announcement calendar."""
    wanted = defaultdict(set)
    announcements = set()
    for r in index.itertuples():
        for d in (pd.Timestamp(r.flow_date), pd.Timestamp(r.effective_open)):
            announcements.add((r.symbol, d))
            for t in [d, *prior_dates(d)]:
                wanted[t.strftime("%Y-%m")].add((r.symbol, DAYS.get_loc(t)))
    groups = []
    for month in sorted(wanted):
        if month > horizon[:7]:
            continue
        keys = pd.DataFrame(sorted(wanted[month]), columns=["symbol", "i"])
        flow = records(month, "flow")[["symbol", "i", "o5", "o331", "tail10", "at1600"]]
        prices = records(month, "opening")[["symbol", "i", "o0", "x385", "t385"]]
        end = day_records(month)[["symbol", "i", "close"]]
        selected = keys.merge(flow, how="left", validate="1:1").merge(
            prices, how="left", validate="1:1").merge(end, how="left", validate="1:1")
        selected["date"] = DAYS[selected.pop("i").to_numpy()]
        groups.append(selected)
    flat = pd.concat(groups, ignore_index=True)
    tape = {}
    for r in flat.itertuples(index=False):
        tape[r.symbol, r.date] = r
    return tape, announcements


def get_value(tape, sym, date, tag):
    record = tape.get((sym, date))
    if not record:
        return np.nan
    if tag in ("at1600", "tail10"):
        v = getattr(record, tag)
        return v if np.isfinite(v) and v > 0 else np.nan
    if record.t385 != 385:
        return np.nan
    if tag == "last5":
        return (record.close/record.x385-1)*1e4
    return (record.x385/getattr(record, tag)-1)*1e4


def control_flow(tape, events, s, d, tag):
    prior = [get_value(tape, s, x, tag) for x in prior_dates(d) if (s, x) not in events]
    return [v for v in prior if np.isfinite(v)]


def flows(index, trades, horizon):
    data = index[index.flow_date <= horizon].copy()
    print("Matching index clocks and volume", len(data), flush=True)
    tape, events = prior_flow_data(data, horizon)
    snapshots, pairs = [], []
    for r in data.itertuples():
        date = pd.Timestamp(r.flow_date)
        record = dict(side=r.side, source_row=r.source_row, symbol=r.symbol, date=date, window=scope(date))
        for tag in ["tail10", "at1600"]:
            ref = control_flow(tape, events, r.symbol, date, tag)
            raw = get_value(tape, r.symbol, date, tag)
            record[tag+"_prior_n"] = len(ref)
            record[tag+"_ratio"] = raw/np.median(ref) if len(ref) >= 2 else np.nan
        # Continuous-session fragments only. Last-minute marks and overnight
        # gaps are diagnostic, never used as available sale prices or signals.
        for tag in ("o331", "last5"):
            y = get_value(tape, r.symbol, date, tag)
            ref = control_flow(tape, events, r.symbol, date, tag)
            record[tag+"_bp"] = y
            record[tag+"_prior_bp"] = without(ref) if len(ref) >= 2 else np.nan
        before = tape.get((r.symbol, date))
        after = tape.get((r.symbol, pd.Timestamp(r.effective_open)))
        if before and after:
            record["overnight_bp"] = (after.o0/before.close-1)*1e4
            record["first5_bp"] = (after.o5/after.o0-1)*1e4
        snapshots.append(record)
    sample = trades[trades.rule.isin(["P.add", "P.drop"])]
    for r in sample.itertuples():
        tag = "o331" if r.rule == "P.add" else "o5"
        key = (r.symbol, r.date)
        assert key in events
        actual = get_value(tape, *key, tag)
        if np.isfinite(actual):
            np.testing.assert_allclose(actual, r.gross_bp, atol=1e-8)
        prior = control_flow(tape, events, *key, tag)
        pairs.append(dict(window=r.window, rule=r.rule, variant="same_ticker",
                          date=r.date, rule_bp=actual, reference_n=len(prior),
                          reference_bp=without(prior) if len(prior) >= 2 else np.nan))
    return snapshots, pairs


def matched_spy(trades, panel):
    spy = panel.quotes["SPY"]
    paired = []
    for r in trades.itertuples():
        day = DAYS.get_loc(r.date)
        if r.outage:
            level = np.nan
        else:
            level = (spy.open[day, r.exit_min]/spy.open[day, r.entry_min]-1)*1e4
        paired.append(dict(window=r.window, rule=r.rule, date=r.date,
                           rule_bp=r.gross_bp if not r.outage else np.nan,
                           reference_bp=level, reference_n=int(np.isfinite(level))))
    return compact(pd.DataFrame(paired), ["window", "rule"])


def calendars(panel, cpi, fed):
    dates = DAYS[:panel.end]
    spy, treasury, nasdaq = [panel.quotes[k] for k in ("SPY", "TLT", "QQQ")]
    both = (spy.close[:, 14] > panel.previous["SPY"]) & (
        treasury.close[:, 14] > panel.previous["TLT"]) & (nasdaq.close[:, 14] > nasdaq.open[:, 0])
    confirm = np.logical_and.reduce([panel.quotes[s].close[:, 284] > panel.quotes[s].close[:, 269]
                                    for s in ("IWM", "QQQ", "SPY")])
    opening = np.logical_and.reduce([panel.quotes[s].close[:, 14] > panel.quotes[s].open[:, 0]
                                   for s in ("IWM", "QQQ", "SPY")])
    lag = np.r_[np.nan, panel.total["SPY"][:-1]]
    mm = DAYS.to_period("M")
    month_end = (~mm.duplicated(keep="last"))[:panel.end]
    release = dates.isin(pd.to_datetime(cpi.date))
    meeting = dates.isin(pd.to_datetime(fed.date))
    scheduled = {"H.bls": release, "H.fed": meeting, "H.panic": lag <= -.02,
                 "P.end": month_end, "M.QQQ": turn(dates), "F.SPY": meeting}
    reactions = {"H.bls": both, "H.fed": confirm, "H.panic": opening}
    return scheduled, reactions


def prior_calendar(trades, panel, cpi, fed):
    scheduled, reactions = calendars(panel, cpi, fed)
    pairs = []
    for r in trades[trades.rule.isin(scheduled)].itertuples():
        target = DAYS.get_loc(r.date)
        assert scheduled[r.rule][target]
        b = panel.quotes[r.symbol]
        lags = DAYS.get_indexer(prior_dates(r.date))
        raw = (b.open[lags, r.exit_plan]/b.open[lags, r.entry_plan]-1)*1e4
        eligible = np.isfinite(raw) & ~scheduled[r.rule][lags]
        observed = r.gross_bp if r.exit_min == r.exit_plan else np.nan
        def append(which, mask, n):
            prior = raw[mask]
            pairs.append(dict(window=r.window, rule=r.rule, variant=which,
                    date=r.date, rule_bp=observed, reference_n=len(prior),
                    reference_bp=without(prior) if len(prior) >= n else np.nan))
        append("same_ticker", eligible, 2)
        if r.rule in reactions:
            assert reactions[r.rule][target]
            append("same_reaction", eligible & reactions[r.rule][lags], 1)
    return pairs


def no_disclosure(main, peers, windows):
    rows = []
    for w in windows:
        for tag in ("up", "down", "break"):
            with_news = replay(main["N."+tag], 3, w).daily
            without_news = replay(peers["peer."+tag], 3, w).daily
            active = with_news.fills.gt(0) & without_news.fills.gt(0)
            for label, days in [("news_active", with_news.fills.gt(0)), ("both_active", active)]:
                u, v = with_news.loc[days], without_news.loc[days]
                rows.append(dict(window=w, rule="N."+tag, sample=label, sessions=len(u),
                        news_trades=u.fills.sum(), peer_trades=v.fills.sum(),
                        news_exposure_pct=u.exposure.mean()*100, peer_exposure_pct=v.exposure.mean()*100,
                        news_day_bp=u.ret.mean()*1e4, peer_day_bp=v.ret.mean()*1e4,
                        mean_delta_bp=(u.ret-v.ret).mean()*1e4,
                        news_total_pct=100*compounds(u.ret), peer_total_pct=100*compounds(v.ret)))
    return pd.DataFrame(rows)


def load_trades(root, windows):
    tables = []
    for w in windows:
        where = "test" if w == "test" else "validate"
        table = pd.read_parquet(CACHE/"runs"/where/f"{w}_ledger.parquet")
        assert len(table) == len(pd.read_csv(root/where/w/"trades.csv.gz", usecols=["rule"]))
        tables.append(table.assign(window=w))
    return pd.concat(tables, ignore_index=True)


def run(root=OUT):
    main, peers = [read_panel(CACHE/"runs"/"test"/(k+".parquet")) for k in ("primary", "peers")]
    folder = root/"test"
    trades = load_trades(root, WINDOWS_USED)
    panel = load_panel(WINDOWS["test"][1])
    index, cpi, fed = calendar_checks()
    snapshots, pairs = flows(index, trades, WINDOWS["test"][1])
    publish(pd.DataFrame(snapshots), folder/"rebalance_volume.csv")
    pairs += prior_calendar(trades, panel, cpi, fed)
    publish(compact(pd.DataFrame(pairs), ["window", "rule", "variant"]), folder/"prior_clocks.csv")
    publish(matched_spy(trades, panel), folder/"spy_clocks.csv")
    publish(no_disclosure(main, peers, WINDOWS_USED), folder/"no_announcement.csv")
    sample = trades[trades.rule == "H.bls"]
    releases = cpi.groupby("date").series.agg(lambda x: "+".join(sorted(x)))
    tags = sample.date.dt.strftime("%Y-%m-%d").map(releases)
    assert tags.notna().all()
    report = sample.groupby(["window", tags.rename("news")]).agg(
        events=("date", "size"), gross_bp=("gross_bp", "mean"), net_bp=("net_bp", "mean"),
        net_usd=("pnl", "sum")).reset_index()
    publish(report, folder/"labor_data.csv")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    run(**vars(cli.parse_args()))
