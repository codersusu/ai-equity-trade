"""Direct 15m opening observations vs 5m components. Plan §34.

Only the signal uses the 15m series. Liquidity history, final known 5m
size, entry and exits remain in the original five-minute vintage.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import direct_open_io as io
import pacific_io as p
from pacific import simulate
from pacific_signals import (JP_DAYS, KEY, CA_RULES, past, rank_japan, japanese_events, destinations,
                             canada_selection, US_SPECIAL)
from scoring import OUT, publish


def combine(market):
    io.check(market)
    original = pd.read_parquet(p.CACHED/f"{market}.parquet")
    other = pd.read_parquet(io.FOLDER/f"{market}.parquet")
    pd.testing.assert_frame_equal(original[["symbol", "day"]], other[["symbol", "day"]])
    fields = [k for k in other if k not in ("symbol", "day")]
    assert not set(fields) & set(original)
    return pd.concat([original, other[fields]], axis=1)


def compare_sources(x, market, start, label):
    dates = p.DATES[market][x.day.to_numpy()]
    direct = x[f"open{start}"].notna()
    five = x[f"dv{start}"].notna()
    rows = dict(date=dates, securities=1, direct=direct, five=five, both=five & direct,
                direct_only=direct & ~five, five_only=five & ~direct)
    for k, last, key in [("open", start, "o"), ("close", start+2, "c")]:
        proxy = x[f"{key}{last}"]
        pair = direct & proxy.notna()
        diff = (x[f"{k}{start}"]/proxy-1).abs()*10000
        rows[k+"_pairs"] = pair
        rows[k+"_10bp"] = pair & diff.gt(10)
        rows[k+"_identical"] = pair & diff.le(1e-6)
    table = pd.DataFrame(rows)
    if market == "jp":
        table = table[table.date.isin(JP_DAYS)]
    else:
        table = table[table.date.ne(p.SHORT)]
    return table.groupby("date").sum().reset_index().assign(window=label)


def formation(x, start):
    """No entry price, no later volume, no later announcement in this frame."""
    c = x[f"close{start}"]
    o = x[f"open{start}"]
    f = pd.DataFrame(dict(symbol=x.symbol, date=p.TOKYO[x.day.to_numpy()], reference=c,
                          known_volume=x[f"v{start+2}"], dv=c*x[f"volume{start}"], liquidity=x.liquidity))
    f["anchor"] = x.groupby("symbol", sort=False).prior_end.shift(1) if start == 0 else x.noon
    f["gap"] = o/f.anchor-1
    f["move"] = c/o-1
    f["breakout"] = x[f"c{start}"].gt(x[f"o{start}"]) & c.gt(x[f"h{start}"])
    f["median15"] = past(f.dv, f.symbol)
    f["rv"] = f.dv/f.median15
    f["permitted"] = (f.liquidity.ge(3e9) & f.reference.ge(1500) & f.dv.ge(75e6)
                      & f.rv.ge(2) & f.known_volume.gt(0))
    f["initial_five"] = x[f"o{start}"].notna()
    return f[f.date.isin(JP_DAYS)].copy()


def tokyo():
    x = combine("jp")
    x["liquidity"] = past(x.turnover.where(x.bars >= 50), x.symbol)
    y = pd.read_csv(p.HOME/"tokyo_lists.csv")
    active = y[y.group.eq("turnover")]
    sets = {"prime": set(active[active.market.eq("Prime")].symbol),
            "turnover": set(active.symbol), "june": set(y.symbol), "all": set(x.symbol)}
    flags, events, _ = japanese_events(sets["all"])
    ordered, covered, opportunity, quality = [], [], [], []
    for label, period, start in (("morning", "am", 0), ("lunch", "pm", 30)):
        quality.append(compare_sources(x, "jp", start, label))
        notices = events.loc[events.period.eq(period), ["symbol", "date", "news_day", "clock", "event"]]
        f = formation(x, start)
        f["idx"] = f.index
        f = f.merge(notices, on=["symbol", "date"], how="left", validate="one_to_one")
        selected, counts = rank_japan(f, sets, period == "pm")
        prices = destinations(x.loc[selected.idx], start+4, 63).reset_index(drop=True)
        picked = selected.drop(columns=["idx", "permitted"]).reset_index(drop=True)
        ordered.append(pd.concat([picked, prices], axis=1).assign(window=label))
        opportunity.append(counts.melt("date", var_name="rule", value_name="eligible").assign(window=label))
        f["current_15"] = f.dv.notna()
        f["history_15"] = f.median15.notna()
        f["news"] = f.event.notna()
        f["range_seen"] = f.news & f.current_15 & f.history_15 & f.gap.notna()
        f["tradable_news"] = f.news & f.permitted
        f["missing_size"] = f.current_15 & f.known_volume.isna()
        cols = ["initial_five", "permitted", "current_15", "history_15", "news",
                "range_seen", "tradable_news", "missing_size"]
        totals = f.groupby("date")[cols].sum().reset_index()
        covered.append(flags.loc[flags.period.eq(period)].merge(totals, on="date").assign(window=label))
    return dict(plans=pd.concat(ordered, ignore_index=True).sort_values(KEY+["rank"]),
                eligible=pd.concat(opportunity, ignore_index=True).sort_values(KEY),
                days=pd.concat(covered, ignore_index=True), sources=pd.concat(quality, ignore_index=True))


def toronto():
    x = combine("ca")
    quality = [compare_sources(x, "ca", i, label) for i, label in ((0, "09:30"), (9, "10:15"))]
    x["date"] = p.TORONTO[x.day.to_numpy()]
    day_coverage, ordered, opportunity = [], [], []
    for day, frame in x.groupby("date"):
        y = frame.set_index("symbol")
        active = day != p.SHORT
        a, b = y.open0, y.close9
        # All three directions come from the 15m source. A missing size
        # limits only the chosen order, never promotes another fund.
        known = pd.DataFrame(dict(reference=b, known_volume=y.v11, move=b/a-1))
        for s in p.FUNDS:
            day_coverage.append(dict(window="open", date=day, symbol=s, full=int(active),
                                     us_exception=int(day in US_SPECIAL), first=int(pd.notna(a[s])),
                                     end=int(pd.notna(b[s])), size_seen=int(pd.notna(y.at[s, "v11"])),
                                     positive=int(known.at[s, "move"] > 0)))
        for rule in (z for z in CA_RULES if z.startswith("B.")):
            choices = canada_selection(known, rule, False) if active else []
            opportunity.append(dict(rule=rule, window="open", date=day, eligible=len(choices)))
            if choices:
                symbol = choices[0]
                prices = destinations(y.loc[[symbol]], 13, 76).loc[symbol]
                ordered.append(dict(rule=rule, date=day, window="open", symbol=symbol, rank=1,
                                    **known.loc[symbol].to_dict(), **prices.to_dict()))
    table = pd.DataFrame(ordered)
    table[["entry_id", "exit_id", "last_id"]] = table[["entry_id", "exit_id", "last_id"]].astype(int)
    return dict(plans=table.sort_values(KEY), eligible=pd.DataFrame(opportunity).sort_values(KEY),
                days=pd.DataFrame(day_coverage), sources=pd.concat(quality, ignore_index=True))


def overlap(basket, root, name):
    """Compare plans, not conditional fills. Count one intersection per stock-day."""
    table = pd.read_csv(root/"test"/f"{name}_plans.csv.gz", parse_dates=["date"], dtype={"event": str})
    keys = ["symbol", "date"]
    shifts = {"morning": ["morning", "delayed"], "lunch": ["lunch", "post_lunch"], "open": ["open", "delay"]}
    rows = []
    for rule, window in basket["eligible"][["rule", "window"]].drop_duplicates().itertuples(index=False):
        plans = basket["plans"]
        fresh = plans[plans.rule.eq(rule) & plans.window.eq(window)]
        for reference in shifts[window]:
            old = table[table.rule.eq(rule) & table.window.eq(reference)]
            common = len(fresh.merge(old, on=keys, validate="one_to_one"))
            rows.append(dict(rule=rule, window=window, reference=reference, direct=len(fresh),
                             components=len(old), shared=common, union=len(fresh)+len(old)-common))
    return pd.DataFrame(rows)


def run(root=OUT):
    for market, name, signal in [("jp", "tokyo", tokyo), ("ca", "toronto", toronto)]:
        data = simulate(signal(), market)
        data["overlap"] = overlap(data, root, name)
        for key, frame in data.items():
            suffix = ".csv" if key in ("summary", "overlap") else ".csv.gz"
            publish(frame, root/"test"/f"direct_{market}_{key}{suffix}", precision="%.17g")
        print(market, len(data["summary"]), "direct paths", len(data["orders"]), "orders", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
