"""Tokyo and Toronto supplemental experiments, plan §§32–33.

No claim of a second independent sample of American market risk. Snapshot
membership, disclosure coverage and the number of observable bars are
reported before each ranking. Signal formation never consults future fills.
"""
import numpy as np
import pandas as pd

from inputs import HOME
from pacific_io import (TOKYO, TORONTO, T_CAL, SHORT, WINDOW, US3, CANADA, SECTORS, CACHED)
from tokyo_news import compare

JP_DAYS = TOKYO[(TOKYO >= "2026-08-18") & (TOKYO <= "2026-12-24")]
JP_RULES = ["X.prime", "X.turnover", "X.june", "X.all"] + [
    f"N.{direction}.{basket}" for direction in ("up", "down", "break") for basket in ("june", "all")]
CA_RULES = ["B.3", "B.7", "B.14", "B.XIU", "B.local", "M.XQQ", "M.XIU"]
KEY = ["rule", "window", "date"]
US_SPECIAL = {pd.Timestamp("2026-11-26"), pd.Timestamp("2026-11-27")}


def past(column, symbol):
    """Lag on a complete session grid before counting available observations."""
    old = column.groupby(symbol, sort=False).shift(1)
    return old.groupby(symbol, sort=False).rolling(20, min_periods=16).median().droplevel(0)


def news_by_window(events, days, valid_days, all_dates):
    """Only take receipts in an observable interval. Include filed weekends.

    The availability of past manifests is an ex-post data-quality check,
    not information available at trading time. Keep gaps in the denominator.
    """
    lookup, flags = {}, []
    t = pd.to_datetime(events.date+" "+events["at"], format="%Y-%m-%d %H:%M")
    for day in days:
        prior = all_dates[all_dates.get_loc(day)-1]
        endpoints = [
            ("am", prior+pd.Timedelta("15:30:00"), day+pd.Timedelta("08:45:00")),
            ("pm", day+pd.Timedelta("11:30:00"), day+pd.Timedelta("12:15:00")),
        ]
        for group, left, right in endpoints:
            valid = day in valid_days and (group == "pm" or prior in valid_days)
            available = events.loc[t.between(left, right)].sort_values(["date", "at", "file_id"])
            unique = available.drop_duplicates("symbol")
            chosen = unique.iloc[:0] if not valid else unique
            lookup[group, day] = chosen
            flags.append(dict(date=day, period=group, prior=prior, covered=int(valid), listed=len(available),
                              candidates=len(chosen)))
    return lookup, pd.DataFrame(flags)


def japanese_events(symbols):
    s = pd.read_csv(HOME/"tokyo_sources.csv", dtype=str)
    dates = set(pd.to_datetime(s.loc[s.group.eq("manifest"), "key"].str[:8], format="%Y%m%d"))
    events = pd.read_csv(HOME/"tokyo_receipts.csv.gz", dtype=str)
    lookup, flags = news_by_window(events, JP_DAYS, dates, TOKYO)
    keys = []
    for (period, day), table in lookup.items():
        keys.append(table.rename(columns={"date": "news_day", "at": "clock", "file_id": "event"}).assign(
            date=day, period=period, in_panel=table.symbol.isin(symbols).astype(int)))
    known = pd.concat(keys, ignore_index=True)
    assert not known.duplicated(["period", "date", "symbol"]).any()
    matched = compare().rename(columns={"_merge": "join_type"})
    matched["in_panel"] = matched.symbol.isin(symbols).astype(int)
    return flags, known, matched


def destinations(x, entry, exit_):
    """Capture execution inputs only after rankings and choices are complete."""
    columns = {f"o{entry}": "buy", f"v{entry}": "buy_v", f"o{entry+1}": "late",
               f"v{entry+1}": "late_v", f"o{exit_}": "sell", f"v{exit_}": "sell_v",
               f"o{exit_+1}": "end", f"v{exit_+1}": "end_v", "last_id": "last_id", "last": "last"}
    return x[list(columns)].rename(columns=columns).assign(entry_id=entry, exit_id=exit_)


def jp_features(x, start):
    f = pd.DataFrame({"symbol": x.symbol, "date": TOKYO[x.day.to_numpy()],
                      "reference": x[f"c{start+2}"], "known_volume": x[f"v{start+2}"],
                      "dv": x[f"dv{start}"], "liquidity": x.liquidity})
    f["anchor"] = x.groupby("symbol", sort=False).prior_end.shift(1) if start < 30 else x.noon
    f["gap"] = x[f"o{start}"]/f.anchor-1
    f["move"] = f.reference/x[f"o{start}"]-1
    f["breakout"] = x[f"c{start}"].gt(x[f"o{start}"]) & f.reference.gt(x[f"h{start}"])
    f["median15"] = past(f.dv, f.symbol)
    f["rv"] = f.dv/f.median15
    f["liquid"] = f.liquidity.ge(3e9)
    f["permitted"] = f.liquid & f.reference.ge(1500) & f.dv.ge(75e6) & f.rv.ge(2)
    return f[f.date.isin(JP_DAYS)].copy()


def rank_japan(features, sets, afternoon):
    f = features
    breakout = f.permitted & f.breakout
    positive = f.permitted & f["event"].notna() & f.move.gt(0)
    choices = {"up": positive & f.gap.between(.02, .20),
               "down": positive & f.gap.between(-.20, -.02),
               "break": breakout & f["event"].notna()}
    masks = {} if afternoon else {"X."+k: breakout & f.symbol.isin(v) for k, v in sets.items()}
    for name in ("up", "down", "break"):
        for bucket in ("june", "all"):
            masks[f"N.{name}.{bucket}"] = choices[name] & f.symbol.isin(sets[bucket])
    selected, counts = [], []
    for rule, mask in masks.items():
        g = f.loc[mask].sort_values(["date", "rv", "symbol"], ascending=[True, False, True]).copy()
        counts.append(g.groupby("date").size().reindex(JP_DAYS, fill_value=0).rename(rule))
        g["rank"] = g.groupby("date").cumcount()+1
        g["rule"] = rule
        selected.append(g.loc[g["rank"].le(3)])
    return pd.concat(selected), pd.concat(counts, axis=1).rename_axis("date").reset_index()


def tokyo():
    x = pd.read_parquet(CACHED/"jp.parquet")
    assert len(x) == 3863*len(TOKYO)
    assert np.array_equal(x.day.to_numpy(), np.tile(np.arange(len(TOKYO)), 3863))
    assert x.symbol.nunique() == 3863 and x.symbol.nunique() == x.symbol.ne(x.symbol.shift()).sum()
    x["liquidity"] = past(x.turnover.where(x.bars >= 50), x.symbol)
    y = pd.read_csv(HOME/"tokyo_lists.csv")
    active = y[y.group.eq("turnover")]
    sets = {"prime": set(active[active.market.eq("Prime")].symbol),
            "turnover": set(active.symbol), "june": set(y.symbol), "all": set(x.symbol)}
    assert sets["prime"] < sets["turnover"] < sets["june"] < sets["all"]
    flags, events, december = japanese_events(sets["all"])
    day_coverage, ordered, opportunity = [], [], []
    for label, start in WINDOW.items():
        period = "pm" if start >= 30 else "am"
        ready = events.loc[events.period.eq(period), ["symbol", "date", "news_day", "clock", "event"]]
        f = jp_features(x, start)
        f["idx"] = f.index
        f = f.merge(ready, on=["symbol", "date"], how="left", validate="one_to_one")
        purchased, counts = rank_japan(f, sets, period == "pm")
        prices = destinations(x.loc[purchased.idx], start+4, 63).reset_index(drop=True)
        picked = purchased.drop(columns=["idx", "permitted", "liquid"]).reset_index(drop=True)
        ordered.append(pd.concat([picked, prices], axis=1).assign(window=label))
        opportunity.append(counts.melt("date", var_name="rule", value_name="eligible").assign(window=label))
        f["current_15"] = f.dv.notna()
        f["history_15"] = f.median15.notna()
        f["news"] = f["event"].notna()
        f["range_seen"] = f.news & f.current_15 & f.history_15 & f.gap.notna()
        f["tradable_news"] = f.news & f.permitted
        f["observed"] = x.bars.to_numpy()[f.idx] > 0
        totals = f.groupby("date")[["observed", "liquid", "current_15", "history_15", "news", "range_seen",
                                   "permitted", "tradable_news"]].sum().reset_index()
        day_coverage.append(flags.loc[flags.period.eq(period)].merge(totals, on="date").assign(window=label))
    return dict(plans=pd.concat(ordered, ignore_index=True).sort_values(KEY+["rank"]),
                eligible=pd.concat(opportunity, ignore_index=True).sort_values(KEY),
                days=pd.concat(day_coverage, ignore_index=True),
                events=events.sort_values(["date", "period", "symbol"]), official=december.sort_values(["date", "symbol"]))


def turn_dates():
    """Never infer month ends or starts from the vendor's truncated period."""
    by_month = pd.Series(T_CAL).groupby(T_CAL.to_period("M"))
    return set(by_month.head(3)) | set(by_month.tail(1))


def canada_selection(known, group, in_month):
    """known is indexed by symbol. A missing first or last bar fails B."""
    qualified = known.loc[known.reference.notna()]
    positives = set(qualified.loc[qualified.move.gt(0)].index)
    if group.startswith("M."):
        a = group[2:]+".TO"
        return [a] if in_month and a in qualified.index else []
    local = ["XIU.TO", "XMD.TO", "XCS.TO"]
    if not set(local if group == "B.local" else US3) <= positives:
        return []
    pools = {"B.3": US3, "B.7": US3+CANADA, "B.14": US3+CANADA+SECTORS,
             "B.XIU": ["XIU.TO"], "B.local": local}
    stocks = [s for s in pools[group] if s in qualified.index
              and (group == "B.XIU" or pd.notna(qualified.at[s, "move"]))]
    return sorted(stocks, key=lambda a: (-float(qualified.at[a, "move"]), a))


def toronto():
    x = pd.read_parquet(CACHED/"ca.parquet")
    assert set(x.symbol) == set(US3+CANADA+SECTORS) and len(x) == 14*len(TORONTO)
    x["date"] = TORONTO[x.day.to_numpy()]
    month_days = turn_dates()
    ordered, opportunity, day_coverage = [], [], []
    for label, offset in (("open", 0), ("delay", 1)):
        for day, frame in x.groupby("date"):
            y = frame.set_index("symbol")
            active = day != SHORT
            month = day in month_days
            signal = y[f"c{offset}"]
            endpoint = y[f"c{11+offset}"]
            breadth = pd.DataFrame(dict(reference=endpoint, known_volume=y[f"v{11+offset}"],
                                        move=endpoint/signal-1))
            calendar = pd.DataFrame(dict(reference=signal, known_volume=y[f"v{offset}"], move=np.nan))
            for s in US3+CANADA+SECTORS:
                day_coverage.append(dict(window=label, date=day, symbol=s, full=int(active),
                                         turn=int(month), us_exception=int(day in US_SPECIAL),
                                         first=int(pd.notna(signal[s])), end=int(pd.notna(endpoint[s])),
                                         positive=int(breadth.at[s, "move"] > 0)))
            for rule in CA_RULES:
                known = calendar if rule.startswith("M.") else breadth
                choices = canada_selection(known, rule, month) if active else []
                opportunity.append(dict(rule=rule, window=label, date=day, eligible=len(choices)))
                if not choices:
                    continue
                symbol = choices[0]
                entry = offset + (2 if rule.startswith("M.") else 13)
                prices = destinations(y.loc[[symbol]], entry, 76).loc[symbol]
                ordered.append(dict(rule=rule, date=day, window=label, symbol=symbol, rank=1,
                                    **known.loc[symbol].to_dict(), **prices.to_dict()))
    p = pd.DataFrame(ordered)
    p[["entry_id", "exit_id", "last_id"]] = p[["entry_id", "exit_id", "last_id"]].astype(int)
    return dict(plans=p.sort_values(KEY), eligible=pd.DataFrame(opportunity).sort_values(KEY),
                days=pd.DataFrame(day_coverage))
