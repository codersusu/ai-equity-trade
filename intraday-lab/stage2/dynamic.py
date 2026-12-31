"""Replay the three existing ETF clocks on dated, monthly lists.

The six original comparators must match decision/quote hashes, all daily
paths, fills and missed entries before any new account is evaluated. New
accounts are diagnostic only. All sizing uses lagged quantities.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import dynamic_io as data
from dynamic_pool import CORE, FOLDER, PERIODS, ROSTER
from ledger import (CAL, CASES, ETF_CLASS, Observation, Plan, PrintPair, WINDOWS,
                    due, replay, replay_days, window_days)
from midas_io import period_days, read_quarter
from notices import calendar_checks
from panels import decisions
from pools import EQUITY, GROUPS
from scoring import OUT, evaluate, infer, publish
from cycle import turn
from stats import compounds

SPLIT = ["develop", "validate", "test"]
PAIRS = {"B.all": "B.3", "B.liquid": "B.39", "M.alt3": "M.core", "M.alt9": "M.sector",
         "F.alt3": "F.core", "F.alt9": "F.sector"}
COUNTS = {k: 1 if k.startswith("B.") else 3 if k.endswith((".core", ".alt3")) else 9
          for k in list(PAIRS)+list(PAIRS.values())}
TIERS = {"normal": None, "uniform": "industry"}


def observation(row, day, rule, score):
    # Reads marks only after both name and clock have been chosen.
    k = 60 if rule.startswith("B.") else 4
    exit_ = {"M": 385, "F": 260, "B": 386}[rule[0]]
    ref = row.c59 if k == 60 else row.c3
    qty = row.cap60 if k == 60 else row.cap4
    p = Plan(day, row.symbol, k, k+1, exit_, ref, int(qty), float(score),
             ETF_CLASS.get(row.symbol, "stock"))
    def prints(late):
        a, b = p.entry+4*late, p.exit+2*late
        return PrintPair(getattr(row, f"o{a}"), getattr(row, f"v{a}"), getattr(row, f"x{b}"),
                         getattr(row, f"v{b}"), int(getattr(row, f"t{b}")))
    return Observation(p, prints(0), prints(1))


def rank(morning, alternatives, calendar, policy):
    """Only receives opening fields. A missing slot is never replaced."""
    chosen = []
    audit = []
    hour = {s: z.c59/z.c0-1 for s, z in morning.items()
            if np.isfinite(z.c59) and np.isfinite(z.c0)}
    if all(hour.get(s, -np.inf) > 0 for s in CORE):
        lists = {"B.3": CORE, "B.39": EQUITY, "B.liquid": CORE.union(alternatives[:36]),
                 "B.all": CORE.union(alternatives)}
        for rule, universe in lists.items():
            present = sorted(s for s in universe if s in hour)
            winner = max(present, key=lambda s: hour[s])
            chosen.append((rule, winner, hour[winner]))
            audit.append(dict(rule=rule, target=len(universe), available=len(present), plans=1))
    for family, yes in [("M", calendar), ("F", policy)]:
        if not yes:
            continue
        pools = {"core": CORE, "sector": GROUPS["sector"],
                 "alt3": alternatives[:3], "alt9": alternatives[:9]}
        for label, universe in pools.items():
            rule = family+"."+label
            present = sorted(s for s in universe if s in morning and np.isfinite(morning[s].c3))
            chosen.extend((rule, s, 0.) for s in present)
            audit.append(dict(rule=rule, target=COUNTS[rule], available=len(present), plans=len(present)))
    return chosen, audit


def schedule():
    _, _, fed = calendar_checks()
    return turn(CAL.dates), CAL.dates.isin(pd.to_datetime(fed.date))


def build(months, orders, coverage, clocks):
    members = pd.read_csv(ROSTER, keep_default_na=False)
    members = members[members.decision.eq("eligible")].sort_values(["month", "position"])
    a, b = clocks
    for m in months:
        table = pd.read_parquet(data.FOLDER/f"{m}.parquet")
        tickers = members.loc[members.month.eq(m), "symbol"].tolist()
        assert CORE.isdisjoint(tickers) and len(set(tickers)) == len(tickers)
        assert not table.duplicated(["date", "symbol"]).any()
        days = CAL.dates[(CAL.dates.to_period("M") == m) & CAL.full]
        assert set(days) == set(table.date)
        by_date = table.groupby("date", sort=True)
        for day, z in by_date:
            i = int(CAL.dates.get_loc(day))
            early = {r.symbol: r for r in z[["symbol", "c0", "c3", "c59"]].itertuples(index=False)}
            selected, review = rank(early, tickers, a[i], b[i])
            if m in PERIODS:
                coverage.extend([dict(date=day, **v) for v in review])
            if not selected:
                continue
            rows = {r.symbol: r for r in z.itertuples(index=False)}
            for rule, s, score in selected:
                if m not in PERIODS and rule in PAIRS:
                    continue
                orders[rule].append(observation(rows[s], i, rule, score))
    return orders


def reference(root, roster):
    """Never use reference hashes to supply missing prices."""
    original = {key: roster[key] for key in PAIRS.values()}
    for phase in ["validate", "test"]:
        ref = pd.read_csv(root/phase/"audit/primary_hashes.csv")
        found = decisions(original, WINDOWS[phase][1])
        pd.testing.assert_frame_equal(found, ref[ref.rule.isin(original)].reset_index(drop=True))
    stats = []
    for w in SPLIT:
        where = root/("validate" if w != "test" else "test")/w
        daily = pd.read_csv(where/"daily.csv.gz", index_col="date", parse_dates=True)
        kwargs = dict(parse_dates=["date"], low_memory=False, keep_default_na=False)
        fills = pd.read_csv(where/"trades.csv.gz", **kwargs)
        miss = pd.read_csv(where/"missed.csv.gz", **kwargs)
        for rule, q in original.items():
            for case in CASES:
                book = replay(q, COUNTS[rule], w, case)
                r = daily[rule+"/"+case]
                assert r.index.equals(book.daily.index)
                np.testing.assert_allclose(r, book.daily.ret, atol=1e-14, rtol=0.)
                if case != "base":
                    continue
                count = []
                for ours, recorded, cols in [
                        (book.trades, fills, ["date", "symbol", "qty", "entry_min", "exit_min", "outage"]),
                        (book.missed, miss, ["date", "symbol", "entry_min", "reason"])]:
                    a = ours[cols].reset_index(drop=True)
                    b = recorded.loc[recorded.rule.eq(rule), cols].reset_index(drop=True)
                    pd.testing.assert_frame_equal(a, b, check_dtype=False)
                    count.append(len(a))
                stats.append(dict(rule=rule, window=w, paths=len(CASES), trades=count[0], missed=count[1],
                                  decision_hash=1, exact_ticket=1, exact_returns=1))
    print("Validated all original ETF checks", len(stats)*len(CASES), flush=True)
    return pd.DataFrame(stats)


def annotate(t, daily):
    """Contemporaneous and final statuses are descriptive only."""
    items = []
    final = pd.Period("2026Q1")
    last_etfs = set()
    for q, group in t.groupby(t.date.dt.to_period("Q")):
        sec = read_quarter(q)
        if q == final:
            last_etfs = set(sec.loc[sec.date.eq(period_days(q)[-1]) & ~sec.stock, "symbol"])
        items.append(group.merge(sec[["date", "symbol", "stock"]], on=["date", "symbol"],
                                 how="left", validate="m:1"))
    assert last_etfs and sum(map(len, items)) == len(t)
    joined = pd.concat(items, ignore_index=True)
    joined["identity"] = np.select([joined.stock.eq(False), joined.stock.eq(True)],
                                   ["ETF", "Stock"], default="missing")
    joined["absent_final"] = (~joined.symbol.isin(last_etfs)).astype(int)
    joined["beyond_39"] = (~joined.symbol.isin(EQUITY)).astype(int)
    assert not joined.duplicated(["rule", "date", "symbol"]).any()
    groups = []
    for (w, rule), z in joined.groupby(["window", "rule"]):
        r = daily[w][rule+"/normal/base"]
        for title, mask in [("original", z.beyond_39.eq(0)), ("new", z.beyond_39.eq(1)),
                            ("outside_final", z.absent_final.eq(1)), ("non_etf", z.identity.ne("ETF"))]:
            part = z[mask]
            effect = part.groupby("date").contribution.sum().reindex(r.index, fill_value=0.)
            groups.append(dict(window=w, rule=rule, condition=title, trades=len(z), subset=len(part),
                               symbols=part.symbol.nunique(), pnl=part.pnl.sum(), ex_pct=100*compounds(r-effect)))
    return (joined.drop(columns="stock").sort_values(["rule", "date", "symbol"]),
            pd.DataFrame(groups))


def run(root=OUT, audit_only=False):
    if (FOLDER/ROSTER.name).read_bytes() != ROSTER.read_bytes():
        raise ValueError("Reconstruct the ETF membership with dynamic_pool.py first")
    if len(pd.read_csv(data.PIN)) != len(data.ALL_MONTHS):
        raise ValueError("All months must be present")
    data.run()
    roster = {x: [] for x in COUNTS}
    coverage = []
    build(data.ALL_MONTHS, roster, coverage, schedule())
    checks = reference(root, roster)
    if audit_only:
        return
    target = root/"test"
    publish(checks, target/"rolling_overlap.csv")
    publish(pd.DataFrame(coverage).sort_values(["date", "rule"]), target/"rolling_clocks.csv.gz")
    info, trades, missed = [], [], []
    days = {}
    for w in SPLIT:
        series = {}
        for rule, seq in roster.items():
            for label, tier in TIERS.items():
                for case in CASES:
                    book = replay_days(seq, COUNTS[rule], case, CAL.dates, window_days(w),
                                       due(case == "historical"), uniform_tier=tier)
                    series[rule+"/"+label+"/"+case] = book.daily.ret
                    attach = dict(window=w, rule=rule)
                    info.append(dict(**attach, tier=label, scenario=case, **evaluate(book)))
                    if label == "normal" and case == "base" and rule in PAIRS:
                        trades.append(book.trades.drop(columns=["notional", "liquidity", "score", "event"])
                                      .assign(**attach))
                        if len(book.missed):
                            missed.append(book.missed.assign(**attach))
        days[w] = pd.DataFrame(series)
        for rule in roster:
            assert days[w][rule+"/normal/free"].equals(days[w][rule+"/uniform/free"])
        print("Computed", w, len(series), "paths", flush=True)
    daily = pd.concat([d.assign(window=w) for w, d in days.items()]).rename_axis("date").reset_index()
    labels, attribution = annotate(pd.concat(trades, ignore_index=True), days)
    normal = {k: days["test"][k+"/normal/base"] for k in PAIRS}
    contrasts = {k+" vs "+v: normal[k]-days["test"][v+"/normal/base"] for k, v in PAIRS.items()}
    calls = infer({**normal, **contrasts}, "rolling_etfs")
    missed_frame = (pd.concat(missed, ignore_index=True) if missed else
                    pd.DataFrame(columns=["date", "symbol", "entry_min", "reason", "window", "rule"]))
    for label, table in [("daily.csv.gz", daily), ("summary.csv", pd.DataFrame(info)),
                         ("trades.csv.gz", labels), ("missed.csv", missed_frame),
                         ("cohorts.csv", attribution), ("inference.csv", calls)]:
        publish(table, target/("rolling_"+label), precision="%.15g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    cli.add_argument("--audit-only", action="store_true")
    run(**vars(cli.parse_args()))
