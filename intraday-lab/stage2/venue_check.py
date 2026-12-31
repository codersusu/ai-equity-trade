"""What changes when the same clocks are visible on more than one facility?

No return path, signal promotion or order generation. The retrospective
fund comparisons are equal-event, matched-only diagnostics. The equity and
Q1 comparisons instead preserve the previously recorded share counts.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from extension import (ENDPOINTS, FROZEN, FULL, infer_signals, intents, pairs, tables)
from inputs import CACHE, PARENT
from ledger import CAL, ETF_CLASS, PrintPair, costs, slots_for
from panels import read_panel
from pools import EQUITY, GROUPS
from scoring import OUT, publish
from venue_control import measurements
import venue_data as source

KEYS = ["date", "symbol", "minute"]
BASIC = ["first", "wait", "volume12", "volume", "last", "age"]
DATES = FULL[FULL >= "2026-01-01"]
REGIONS = {"reference": DATES[DATES <= FROZEN], "extension": DATES[DATES > FROZEN]}
REFERENCE = {"B": 59, "F": 3, "M": 3, "H": 284}


def assemble(frames):
    """Combine the first and last second across all matching reports.

    A second may have multiple prints on a facility. Pool those individual
    prices, without collapsing to a median of venue medians.
    """
    t = pd.concat([f for f in frames if len(f)], ignore_index=True)
    by = t.groupby(KEYS, sort=True)
    base = by.agg(wait=("lag", "min"), age=("age", "min"), volume12=("volume12", "sum"),
                  volume=("volume", "sum"), venues=("center", "nunique"))
    for name, distance, field in (("first", "lag", "prices_first"), ("last", "age", "prices_last")):
        sel = t[t[distance].eq(by[distance].transform("min"))]
        # Explode lists only on the earliest/latest second of interest.
        points = sel[KEYS+[field]].explode(field)
        points[field] = points[field].astype(float)
        base[name] = points.groupby(KEYS)[field].median()
    assert base.notna().all().all() and (base.volume >= base.volume12).all()
    assert (base[["first", "last", "volume"]] > 0).all().all()
    assert (base.wait+base.age <= 59).all()
    return base


def read_month(m, original):
    check = pd.read_csv(source.PIN)
    flags = check[check.month.eq(m)]
    frames = []
    assert len(flags) == 7 and set(flags.center) == set("DBQN")
    for row in flags.itertuples():
        path, meta = source.locations(row.file)
        assert source.sha(path) == row.panel_sha256
        frame = pd.read_parquet(path)
        assert len(frame) == row.minutes and not frame.duplicated(KEYS).any()
        if len(frame):
            assert frame.date.dt.to_period("M").eq(pd.Period(m)).all()
        frame["center"] = row.center
        frames.append(frame)
        if row.center == "N":
            # Compare the separate implementation on the original venue
            # to the entire registered one-facility panel, not just trades.
            observed = assemble([frame]).reset_index()
            subset = observed[observed.symbol.isin(EQUITY) & observed.minute.isin(source.MARKS)]
            a = subset.set_index(KEYS).sort_index()[BASIC]
            b = original[original.index.get_level_values("date").to_period("M") == m].sort_index()[BASIC]
            pd.testing.assert_frame_equal(a, b, check_dtype=False, check_categorical=False, rtol=1e-12)
    return assemble(frames)


def coverage(all_reports, original):
    output = []
    for period, days in REGIONS.items():
        for group, names in GROUPS.items():
            if group == "reference":
                continue
            for m in source.TIMES:
                expected = pd.MultiIndex.from_product([days, names, [m]], names=KEYS)
                all_ = all_reports.reindex(expected)
                ny = original.reindex(expected)
                seen = all_.wait.notna()
                if m in source.MARKS:
                    common = ny.wait.notna()
                    assert (all_.wait[common] <= ny.wait[common]).all() and seen[common].all()
                    earlier = int((all_.wait < ny.wait).sum())
                    base = common.sum()
                else:
                    earlier = base = np.nan
                output.append(dict(period=period, group=group, minute=m, possible=len(expected),
                    ny=base, seen=int(seen.sum()), in_12=int((all_.wait < 12).sum()),
                    last_12=int((all_.age < 12).sum()), sooner=earlier,
                    two_venues=int((all_.venues >= 2).sum()), wait_median=all_.wait.dropna().median()))
    return pd.DataFrame(output)


def sources_of_decisions(hourly, ny, wide, selected, main):
    h, old, hour_ok, ny_ok, fed = infer_signals(hourly, ny, selected)
    combined, broad, _, wide_ok, _ = infer_signals(hourly, wide, selected)
    # H.fed in 'h' actually relies on the one-facility tape. All other
    # entries in the dictionary are based on the hourly fund signal.
    for name in broad:
        assert h[name] == combined[name]
    rows = []
    for scope, days in REGIONS.items():
        for code in [*broad, "H.fed"]:
            common = pd.Series(True, index=DATES)
            alt = {"ny": (old.get(code, h[code]), ny_ok[code])}
            if code != "H.fed":
                alt["hour"] = (h[code], hour_ok[code])
            if scope == "reference":
                alt["minute"] = ({CAL.dates[p.plan.day]: p.plan.symbol for p in main[code]}, common)
            test = broad.get(code, combined[code])
            eligible = days if code != "H.fed" else days[days.isin(FULL[fed])]
            for anchor, (prior, valid) in alt.items():
                usable = eligible[(wide_ok[code].reindex(eligible) & valid.reindex(eligible)).to_numpy()]
                for variant, sample in [("all", eligible), ("observed", usable)]:
                    rows.append(dict(period=scope, rule=code, other=anchor, sample=variant, sessions=len(sample),
                                     **pairs(test, prior, sample)))
    events = intents(h, selected, fed)
    events = events[events.date.isin(DATES)].copy()
    events["signal"] = events.rule.str[0].map({"B": "hour", "M": "calendar", "F": "calendar", "H": "ny"})
    extras = []
    for code, mapping in {**broad, "H.fed": combined["H.fed"]}.items():
        for d, sym in mapping.items():
            if d in DATES:
                extras.append(dict(date=d, rule=code, symbol=sym, signal="pooled"))
    all_intents = pd.concat([events, pd.DataFrame(extras)], ignore_index=True)
    assert not all_intents.duplicated(["signal", "rule", "date", "symbol"]).any()
    return all_intents.sort_values(["signal", "rule", "date", "symbol"]), pd.DataFrame(rows)


def matched(a, b, q, symbol, exit_minute):
    """One existing position, or one hypothetical fixed ETF allocation."""
    gross = net = stress = np.nan
    one, two = a is not None, b is not None
    enough, prompt = np.nan, np.nan
    if one and two:
        gross = 1e4*(b.first/a.first-1)
        if q > 0:
            pair = PrintPair(a.first, a.volume, b.first, b.volume, exit_minute)
            group = ETF_CLASS.get(symbol, "stock")

            def estimate(side):
                debit, credit, _ = costs(q, pair, side, group)
                return (credit-debit)*1e4/(q*a.first)

            net, stress = estimate("base"), estimate("stress")
            enough = int(q <= min(a.volume, b.volume))
            prompt = int(q <= min(a.volume12, b.volume12))
    return dict(entry=int(one), exit=int(two), wait_in=a.wait if one else np.nan,
                wait_out=b.wait if two else np.nan, gross_bp=gross, net_bp=net,
                stress_bp=stress, size_observed=enough, size_12=prompt)


def lookup(data):
    return {r.Index: r for r in data.itertuples()}


def alternate(events, single, union):
    answer = []
    for t in events.itertuples():
        key = (t.date, t.symbol)
        ref = union.get((*key, REFERENCE[t.rule[0]]))
        q = int(27_000/slots_for(t.rule)/ref.last) if ref is not None else 0
        start, end = ENDPOINTS[t.rule[0]][:2]
        prefix = dict(date=t.date, symbol=t.symbol, rule=t.rule, signal=t.signal,
                      period="reference" if t.date <= FROZEN else "extension", reference=int(q > 0))
        for mode, tape, i, j in [("ny", single, start, end), ("pooled", union, start, end),
                                 ("later", union, start+4, end+2)]:
            timing = matched(tape.get((*key, i)), tape.get((*key, j)), q, t.symbol, j)
            answer.append(dict(**prefix, timing=mode, **timing))
    return pd.DataFrame(answer)


def report_alternate(rows):
    results = []
    for (period, name, signal, method), t in rows.groupby(["period", "rule", "signal", "timing"]):
        g = t.groupby("date")
        covered = t.gross_bp.notna()
        valid = t.net_bp.notna()
        complete = g.gross_bp.count().eq(g.size())
        priced = g.net_bp.count().eq(g.size())
        family = name[0]
        if family in ["F", "M"]:
            assert g.size().eq(slots_for(name)).all()
        clean = g.gross_bp.mean()[complete]
        net = g.net_bp.mean()[priced]
        shock = g.stress_bp.mean()[priced]
        results.append(dict(period=period, rule=name, signal=signal, timing=method,
             legs=len(t), days=len(g), seen=int(covered.sum()), seen_12=int((t.wait_in.lt(12) & t.wait_out.lt(12)).sum()),
             matched_qty=valid.sum(), size_met=t.size_observed.sum(), size_12=t.size_12.sum(),
             mean_bp=t.gross_bp.mean(), all_clocks=len(clean), gross_full_bp=clean.mean(),
             all_priced=len(net), net_full_bp=net.mean(), stress_full_bp=shock.mean(),
             net_wins=int(net.gt(0).sum()), net_ex_best_bp=net.drop(net.nlargest(1).index).mean(),
             fee_subset_gross_bp=g.gross_bp.mean()[priced].mean()))
    return pd.DataFrame(results)


def original_orders(root):
    original = pd.read_csv(root/"test/test/trades.csv.gz", parse_dates=["date"], keep_default_na=False)
    t = original.loc[original.date.isin(REGIONS["reference"])].copy()
    t["scope"] = "primary"
    t["mark"] = t.exit_min.where(t.outage.eq(0), t.exit_plan)
    previous = pd.read_csv(PARENT/"results/orders.csv", parse_dates=["date"], keep_default_na=False)
    p = previous[previous.date.isin(REGIONS["extension"]) & previous.rule.eq("C.X")].copy()
    assert p.outage.eq(0).all() and p.entry_sec.eq(16*60).all() and p.exit_sec.eq(385*60).all()
    p = p.assign(entry_min=16, mark=385, scope="legacy")
    fields = ["scope", "date", "rule", "symbol", "entry_min", "mark", "qty", "outage", "net_bp", "gross_bp"]
    z = pd.concat([t[fields], p[fields]], ignore_index=True)
    assert not z.duplicated(["scope", "date", "rule", "symbol"]).any()
    return z


def review(z, union, by_month):
    revised = []
    for t in z.itertuples():
        key = (t.date, t.symbol)
        a = union.get((*key, t.entry_min))
        b = union.get((*key, t.mark))
        gap = matched(a, b, t.qty, t.symbol, t.mark)
        revised.append(dict(scope=t.scope, month=t.date.strftime("%Y-%m"), date=t.date, rule=t.rule,
               symbol=t.symbol, outage=t.outage, original_gross_bp=t.gross_bp,
               original_net_bp=t.net_bp, **gap))
    data = pd.DataFrame(revised)
    output = []
    keys = ["scope", "rule", "outage"]+(["month"] if by_month else [])
    for label, obs in data.groupby(keys):
        change = (obs.gross_bp-obs.original_gross_bp).dropna()
        paired = obs[obs.net_bp.notna()]
        output.append(dict(**dict(zip(keys, label, strict=True)), orders=len(obs), seen=len(change),
                      size_met=int(obs.size_observed.sum()), size_12=int(obs.size_12.sum()),
                      fast=int((obs.wait_in.lt(12) & obs.wait_out.lt(12)).sum()),
                      original_gross_bp=obs.original_gross_bp.mean(),
                      original_net_bp=obs.original_net_bp.mean(), prior_matched_bp=paired.original_net_bp.mean(),
                      reprice_matched_bp=paired.net_bp.mean(), change_mean_bp=change.mean(),
                      median_abs_bp=change.abs().median(), p90_abs_bp=change.abs().quantile(.90),
                      above_50=int(change.abs().gt(50).sum())))
    return data, pd.DataFrame(output)


def run(root=OUT):
    main = read_panel(CACHE/"runs"/"test"/"primary.parquet")
    selection = pd.read_csv(root/"selection.csv").set_index("account").symbol.to_dict()
    hourly, tape, _ = tables()
    recent = tape[tape.index.get_level_values("date").isin(DATES)]
    wide = pd.concat([read_month(m, recent) for m in source.MONTHS]).sort_index()
    assert wide.index.is_unique
    evidence = coverage(wide, recent)
    choices, comparisons = sources_of_decisions(hourly, recent, wide, selection, main)
    union = lookup(wide)
    detail = alternate(choices, lookup(recent), union)
    summaries = report_alternate(detail)
    orders = original_orders(root)
    changes, restore = review(orders, union, False)
    _, calendar = review(orders, union, True)
    stage = root/"test"
    extra = measurements(wide, DATES, detail)
    for key, table in dict(coverage=evidence, signals=comparisons, summary=summaries, orders=restore,
                           by_month=calendar, funds=detail, replacements=changes, **extra).items():
        filename = "venues_"+key+(".csv.gz" if key in ("funds", "replacements", "previous", "paired") else ".csv")
        publish(table, stage/filename, precision="%.12g")
    print("Combined and checked", len(wide), "minute marks across", len(source.MONTHS), "months")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    run(**vars(cli.parse_args()))
