"""Independent, one-day-at-a-time stock ranking checks.

Rebuild each first regular session and the busiest mapped earnings day of
each month, plus every add/drop day. Only the decision fields are read for
today. The second sample is deliberately rich in events and is never used
to estimate returns. Date and CIK checks cover all linked filings.
"""
import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from historical import FULL_DAYS, direct, sources
from inputs import CACHE
from issuers import DAYS, events_for, next_trade, overnight, releases, eps_events, buy_events
from ledger import CAL, WINDOWS
from notices import calendar_checks
from panels import read_panel
from scoring import OUT, publish
from stock_rules import STOCKS, day_records, old_pool, records

OPEN = [s for s in STOCKS if s[0] != "P"]+["peer.up", "peer.down", "peer.break"]
END = WINDOWS["test"][1]
OLD = set(old_pool())


def known_events(src, end):
    n = len(CAL.before(end).dates)
    source = {"results": overnight(releases()),
              "eps": next_trade(eps_events(src.reports)), "buy": next_trade(buy_events(end))}
    rows = []
    for kind, raw in source.items():
        data, _ = events_for(raw, kind, src.model, n)
        day = DAYS[data.i]
        time = pd.DatetimeIndex(pd.to_datetime(data.reported))
        if kind == "results":
            assert (time >= DAYS[data.i-1]+pd.Timedelta(hours=16)).all()
            assert (time <= day+pd.Timedelta(hours=9, minutes=15)).all()
            assert CAL.full[data.i-1].all()
        else:
            assert (time < day).all() and (time >= DAYS[data.i-1]).all()
        assert CAL.full[data.i].all()
        rows.append(data)
    return pd.concat(rows, ignore_index=True)


def schedule(end, events):
    active = FULL_DAYS[(FULL_DAYS >= "2015-01-01") & (FULL_DAYS <= end)]
    first = active[~active.to_period("M").duplicated()]
    schedule = defaultdict(set)
    for d in first:
        schedule[d].add("first")
    early = events[events.kind == "results"]
    counts = early.groupby("i").size()
    for i in counts.groupby(DAYS[counts.index].to_period("M")).idxmax():
        schedule[DAYS[i]].add("earnings")
    notices = calendar_checks()[0]
    by_day = defaultdict(list)
    for r in notices.itertuples():
        d = pd.Timestamp(r.flow_date if r.side == "add" else r.effective_open)
        if d <= pd.Timestamp(end):
            schedule[d].add("index")
            by_day[d].append((r.side, r.symbol, str(r.source_row)))
    return schedule, by_day


def prior(day):
    cut = FULL_DAYS.searchsorted(day)
    dates = FULL_DAYS[cut-20:cut]
    days = DAYS.get_indexer(dates)
    frames = [day_records(str(m)) for m in dates.to_period("M").unique()]
    frame = pd.concat(frames, ignore_index=True)
    view = frame[frame.i.isin(days)]
    assert len(days) == 20 and view.i.lt(DAYS.get_loc(day)).all()
    return view


def threshold(rows, field, minimum):
    stats = rows.groupby("symbol")[field].agg(["median", "count"])
    return stats.loc[stats["count"] >= minimum, "median"]


def liquid(history):
    flow = threshold(history[history.minutes >= 300], "dollars", 16)
    return flow[flow >= 20_000_000]


def index_choices(memo, liq, day, tape):
    seen = defaultdict(list)
    if day in FULL_DAYS:
        for side, s, token in memo:
            if s not in liq or s not in tape.index:
                continue
            d = 330 if side == "add" else 4
            row = tape.loc[s]
            value, cap = row[f"c{d-1}"], row[f"cap{d}"]
            if value >= 10 and cap >= 1:
                seen["P."+side].append((s, liq[s], value, int(cap), token))
    return seen


def early_choices(day, src, announcements, past, table, liq, *, asof=None):
    i = DAYS.get_loc(day)
    if asof is None:
        asof = direct(src, day)
    sp = src.members
    today = set(sp.columns[sp.loc[day]])
    large = liq[liq.index.isin(today)].sort_index().sort_values(ascending=False, kind="stable")
    largest = set(large.index[:100])
    typical = threshold(past, "dv15", 16)
    hist = past[past.symbol.isin(sp.columns)]
    held = sp.to_numpy()[hist.i.to_numpy(), sp.columns.get_indexer(hist.symbol)]
    index_median = threshold(hist[held], "dv15", 16)
    prev = day_records(str(DAYS[i-1].to_period("M")))
    yesterday = prev[prev.i == i-1].set_index("symbol").close
    now = day_records(str(day.to_period("M")))
    now = now[now.i == i].set_index("symbol").dv15
    events = {(r.symbol, r.kind): (r.accession, r.score) for r in announcements.itertuples()}
    seen = defaultdict(list)
    for row in table.itertuples():
        s = row.symbol
        if not (row.c14 >= 10 and row.cap15 >= 1 and s in asof.index):
            continue
        size = int(row.cap15)
        dv = now[s]
        r = dv/typical.get(s, np.nan)
        index_r = dv/index_median.get(s, np.nan)
        broke = row.c4 > row.o0 and row.c14 > row.h5

        def take(name, value, ev=""):
            seen[name].append((s, value, row.c14, size, ev))

        if s in OLD and broke and r >= 2:
            take("X.65", r)
        if s in today and broke and index_r >= 2:
            take("X.sp", index_r)
            if s in largest and dv >= 500_000:
                take("X.100", index_r)
        if not (s in liq and asof.at[s, "sic"] > 0 and dv >= 500_000):
            continue
        for tag in ("buy", "eps"):
            if (s, tag) in events:
                a, score = events[s, tag]
                take("N."+tag, score, a)
        if not r >= 2:
            continue
        document = events.get((s, "results"), ("", 0))[0]
        label = "N." if document else "peer."
        if broke:
            take("X.sec", r)
            if s not in today:
                take("X.ex", r)
            take(label+"break", r, document)
        if CAL.full[i-1] and row.c14 > row.o0:
            gap = row.o0/yesterday.get(s, np.nan)-1
            if .02 <= gap <= .20:
                take(label+"up", r, document)
            elif -.20 <= gap <= -.02:
                take(label+"down", r, document)
    return seen


def compare(choices, expected, day, label):
    ranked = sorted(choices, key=lambda x: (-x[1], x[0]))[:3]
    assert len(ranked) == len(expected), (day, label, len(ranked), len(expected))
    for (s, score, price, limit, doc), p in zip(ranked, expected, strict=True):
        assert (s, price, limit, doc) == (p.symbol, p.reference, p.cap, p.event), (day, s, label)
        np.testing.assert_allclose(score, p.score, rtol=2e-13)
    return dict(date=day, rule=label, candidates=len(choices), selected=len(ranked))


def audit(main, end, stop_after=None):
    src = sources(end)
    events = known_events(src, end)
    calendar, notices = schedule(end, events)
    expected = defaultdict(list)
    for label in [*OPEN, "P.add", "P.drop"]:
        for order in main[label]:
            expected[label, DAYS[order.plan.day]].append(order.plan)
    month = None
    rows = []
    for ix, day in enumerate(sorted(calendar)):
        if stop_after is not None and ix >= stop_after:
            break
        i = DAYS.get_loc(day)
        tags = calendar[day]
        stamp = str(day.to_period("M"))
        if stamp != month:
            month = stamp
            # Explicitly discard all current-day execution and exit fields.
            early = records(month, "opening")[["symbol", "i", "o0", "h5", "c4", "c14", "cap15"]]
            flow = records(month, "flow")[["symbol", "i", "c329", "c3", "cap330", "cap4"]]
            if stamp.endswith("-12"):
                print(stamp, "checked", len(rows), flush=True)
        history = prior(day)
        adv = liquid(history)
        if "index" in tags:
            selected = index_choices(notices[day], adv, day, flow[flow.i == i].set_index("symbol"))
            for k in ("P.add", "P.drop"):
                rows.append(dict(sample="notice", **compare(selected[k], expected[k, day], day, k)))
        if tags & {"earnings", "first"}:
            today = early[early.i == i]
            items = early_choices(day, src, events[events.i == i], history, today, adv)
            for k in OPEN:
                rows.append(dict(sample="+".join(sorted(tags-{"index"})),
                                 **compare(items[k], expected[k, day], day, k)))
    return pd.DataFrame(rows)


def run(root=OUT):
    main, peer = [read_panel(CACHE/"runs"/"test"/(k+".parquet")) for k in ("primary", "peers")]
    result = audit({**main, **peer}, END)
    publish(result, root/"test"/"stock_asof.csv.gz")
    print("Independently checked", result.selected.sum(), "instructions in", len(result), "rule-days")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    run(**vars(cli.parse_args()))
