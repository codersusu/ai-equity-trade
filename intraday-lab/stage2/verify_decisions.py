"""Verify every main decision, including absences and missed entries.

Offline optional check after a primary rebuild. The published sample of
stock decisions was originally restricted to certain dates. Walk all dates,
recreate the issuer association and event window literally, and compare
against both the private decision panels and the published order records.
The minute reductions, filing facts, compiled EPS and purchases, index
history, announcements and exchange calendar remain shared inputs.
"""
from collections import Counter, defaultdict
from dataclasses import replace
from itertools import chain

import pandas as pd

import asof_funds
import asof_stocks as stocks
from historical import direct, sources
from inputs import CACHE, HOME, sha
from issuers import DAYS, buy_events, eps_events, releases
from ledger import CAL, WINDOWS
from panels import read_panel
from quick_check import records
from scoring import OUT
from stock_rules import STOCKS


END = WINDOWS["test"][1]
FIRST = pd.Timestamp(WINDOWS["develop"][0])
LAST = pd.Timestamp(END)
PERIODS = ("develop", "validate", "test")
TYPES = ("results", "eps", "buy")


def during(frame, start, stop, inclusive=False):
    """Slice a sorted timestamp index; include stop only for the 09:15 boundary."""
    i = frame.index.searchsorted(start)
    j = frame.index.searchsorted(stop, side="right" if inclusive else "left")
    return frame.iloc[i:j]


def announcements(src):
    return {"results": releases().assign(score=1.).set_index("local").sort_index(),
            "eps": eps_events(src.reports).set_index("date").sort_index(),
            "buy": buy_events(END).set_index("date").sort_index()}


def windows(files, day, previous, prior_full):
    for kind in TYPES:
        if kind == "results":
            if not prior_full:
                continue
            start = previous+pd.Timedelta(hours=16)
            stop = day+pd.Timedelta(hours=9, minutes=15)
            yield kind, during(files[kind], start, stop, inclusive=True)
        else:
            yield kind, during(files[kind], previous, day)


def resolve(issuer, subsets):
    """Map all candidates from the historical crosswalk reconstructed for this day."""
    eligible = issuer[issuer.sic > 0]
    assert eligible.cik.is_unique
    mapping = dict(zip(eligible.cik, zip(eligible.index, eligible.sic, strict=True), strict=True))
    winners = {}
    counts = Counter()
    for kind, subset in subsets:
        counts[kind+"_seen"] += len(subset)
        for t in subset.itertuples():
            if t.cik not in mapping:
                continue
            symbol, sic = mapping[t.cik]
            if kind == "buy" and t.filed_symbol != symbol:
                continue
            counts[kind+"_linked"] += 1
            key = symbol, kind
            stamp = t.Index.strftime("%Y-%m-%d %H:%M:%S" if kind == "results" else "%Y-%m-%d")
            value = (-t.score, t.accession, t.cik, sic, stamp)
            if key not in winners or value[:2] < winners[key][:2]:
                winners[key] = value
    return winners, counts


def public(main):
    nested = set()
    for window in PERIODS:
        folder = OUT/("test" if window == "test" else "validate")/window
        for t in chain(records(folder/"trades.csv.gz"), records(folder/"missed.csv.gz")):
            key = t["date"], t["rule"], t["symbol"], int(t["entry_min"])
            assert key not in nested, key
            assert window == t["window"] and WINDOWS[window][0] <= key[0] <= WINDOWS[window][1]
            nested.add(key)
    counts = Counter()
    for name, items in main.items():
        for obs in items:
            p = obs.plan
            if DAYS[p.day] >= FIRST:
                nested.remove((str(DAYS[p.day].date()), name, p.symbol, p.entry))
                counts["stock" if name in STOCKS else "fund"] += 1
    assert not nested and len(main) == 42
    print("All published instruction keys (including misses)", dict(counts), flush=True)
    return counts


def stock_walk(all_orders):
    src = sources(END)
    # Keep names excluded from trading for the filing join check only.
    expanded = replace(src, names=src.names.union(pd.Index(src.links.ticker.unique())))
    files = announcements(src)
    events = stocks.known_events(src, END)
    known = defaultdict(dict)
    for r in events.itertuples():
        key = r.symbol, r.kind
        assert key not in known[r.i]
        known[r.i][key] = (-r.score, r.accession, r.cik, r.sic, r.reported)
    _, notices = stocks.schedule(END, events)
    old = {(d.date, d.rule): (d.candidates, d.selected)
           for d in pd.read_csv(OUT/"test/stock_asof.csv.gz").itertuples()}
    plans = defaultdict(list)
    for k in [*stocks.OPEN, "P.add", "P.drop"]:
        decision = {"P.add": 330, "P.drop": 4}.get(k, 15)
        for obs in all_orders[k]:
            p = obs.plan
            assert (p.decide, p.entry, p.exit) == (decision, decision+1, 385)
            plans[p.day, k].append(p)
    totals, selected, candidates = Counter(), Counter(), Counter()
    annual, monthly = defaultdict(Counter), defaultdict(Counter)
    last = None
    for i, day in enumerate(DAYS):
        if day < FIRST or day > LAST:
            continue
        totals["days"] += 1
        found = defaultdict(list)
        if CAL.full[i]:
            totals["full"] += 1
            stamp = str(day.to_period("M"))
            if stamp != last:
                if last is None or stamp.endswith("-01"):
                    print("At", stamp, "checked", totals["full"]-1, "full days", flush=True)
                last = stamp
                early = stocks.records(stamp, "opening")[["symbol", "i", "o0", "h5", "c4", "c14", "cap15"]]
                flow = stocks.records(stamp, "flow")[["symbol", "i", "c329", "c3", "cap330", "cap4"]]
            issuer = direct(expanded, day)
            joins, n = resolve(issuer, windows(files, day, DAYS[i-1], CAL.full[i-1]))
            assert joins == known.pop(i, {}), (day, list(joins.items())[:2])
            totals.update(n)
            annual[day.year].update(n)
            linked = Counter(k+"_mapped" for s, k in joins)
            totals.update(linked)
            monthly[stamp].update(linked)
            history = stocks.prior(day)
            adv = stocks.liquid(history)
            today = early[early.i == i]
            found.update(stocks.early_choices(day, src, events[events.i == i], history, today,
                                              adv, asof=issuer.loc[src.names]))
            if day in notices:
                found.update(stocks.index_choices(notices[day], adv, day, flow[flow.i == i].set_index("symbol")))
        for k in [*stocks.OPEN, "P.add", "P.drop"]:
            v = stocks.compare(found[k], plans.pop((i, k), []), day, k)
            selected[k] += v["selected"]
            candidates[k] += v["candidates"]
            if CAL.full[i] and k in stocks.OPEN:
                monthly[stamp][k+"_selected"] += v["selected"]
                monthly[stamp][k+"_choices"] += v["candidates"]
            totals["zero_instruction"] += int(not v["selected"])
            old_key = str(day.date()), k
            if old_key in old:
                assert old.pop(old_key) == (v["candidates"], v["selected"]), old_key
    assert not known and not plans and not old
    # Also compare the sizes of the competition for seats. Incorrectly
    # admitting a lower-ranked stock need not change any winning ticket.
    who = OUT/"test/audit"
    expected_monthly, expected_annual = defaultdict(Counter), defaultdict(Counter)
    for r in records(who/"mapping.csv"):
        expected_annual[int(r["year"])][r["kind"]+"_seen"] = int(r["releases"])
        expected_annual[int(r["year"])][r["kind"]+"_linked"] = int(r["usable"])
    for r in records(who/"event_counts.csv"):
        expected_monthly[r["month"]][r["kind"]+"_mapped"] = int(r["mapped"])
    for r in records(who/"stock_counts.csv"):
        expected_monthly[r["month"]][r["rule"]+"_selected"] = int(r["selected"])
        expected_monthly[r["month"]][r["rule"]+"_choices"] = int(r["candidates"])
    assert annual == expected_annual
    assert monthly == expected_monthly
    assert len(monthly) == 135 and len(annual) == 12
    print("All monthly candidate, signal and annual filing totals confirmed")
    print("Chronological checks", dict(totals))
    print("Stock choices by rule", {k: (candidates[k], selected[k]) for k in sorted(selected)})
    print("Stock and control checks", selected.total(), "instructions in", len(selected)*totals["days"],
          "rule-days", flush=True)
    return sum(selected[k] for k in STOCKS)


def run():
    if not __debug__:
        raise RuntimeError("Run without -O")
    for line in (HOME/"local_run.sha256").read_text().splitlines():
        digest, name = line.split("  ")
        if name in {"test/primary.parquet", "test/single.parquet", "test/peers.parquet"}:
            assert sha(CACHE/"runs"/name) == digest, name
    main, peer = [read_panel(CACHE/"runs"/"test"/(k+".parquet")) for k in ("primary", "peers")]
    keys = public(main)
    fund, single = asof_funds.reconstruct(len(DAYS))
    assert set(main) == set(fund) | set(STOCKS) and not set(fund) & set(STOCKS)
    reproduced = pd.concat([asof_funds.compare(main, fund, "primary", len(DAYS)),
                            asof_funds.compare(read_panel(CACHE/"runs/test/single.parquet"),
                                               single, "single", len(DAYS))], ignore_index=True)
    pd.testing.assert_frame_equal(reproduced, pd.read_csv(OUT/"test/fund_asof.csv"))
    assert sum(DAYS[d] >= FIRST for group in fund.values() for d, s in group) == keys["fund"]
    print("Fund decisions including warm-up and individual funds", reproduced.confirmed.sum(), flush=True)
    del fund, single
    assert stock_walk({**main, **peer}) == keys["stock"]
    print("Verified", keys.total(), "main instructions, including all misses.")


if __name__ == "__main__":
    run()
