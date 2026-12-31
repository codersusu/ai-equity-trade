"""Fixed previous-weekday comparisons on the four-facility panel (§24).

Descriptive equal-event comparisons, not a reconstruction of order fills.
Only changes and status codes are released, not redistributed raw reports.
"""
import numpy as np
import pandas as pd

from extension import CORE, ENDPOINTS, panel
from cycle import turn

RULES = ["B.3", "B.12", "B.30", "B.39", "M.QQQ"]


def states(wide, dates):
    first = panel(wide, 0, "last").loc[dates, CORE]
    last = panel(wide, 59, "last").loc[dates, CORE]
    known = (last.notna() & first.notna()).all(axis=1)
    up = last.gt(first).all(axis=1)
    return {"B": pd.Series(np.where(~known, "incomplete", np.where(up, "triggered", "quiet")),
                           index=dates).to_dict(),
            "M": dict(zip(dates, np.where(turn(dates), "triggered", "quiet"), strict=True))}


def observe(orders, signals, marks):
    result = []
    for t in orders.itertuples():
        family = t.rule[0]
        start, end = ENDPOINTS[family][:2]
        for offset in range(5):
            d = t.date-pd.Timedelta(weeks=offset)
            state = signals[family].get(d, "closed")
            if offset == 0:
                assert state == "triggered"
                state = "signal"
            a = b = np.nan

            def move(symbol):
                left = marks.get((d, symbol, start), np.nan)
                right = marks.get((d, symbol, end), np.nan)
                return (right/left-1)*1e4

            if state in ("quiet", "signal"):
                a, b = move(t.symbol), move("SPY")
                if not offset:
                    np.testing.assert_allclose(a, t.gross_bp, atol=1e-8, equal_nan=True)
                if not np.isfinite(a+b):
                    state = "missing"
            result.append(dict(rule=t.rule, date=t.date, symbol=t.symbol, weeks=offset, reference=d,
                               state=state, asset_bp=a, spy_bp=b))
    return pd.DataFrame(result)


def compare(orders, observations):
    keys = ["rule", "date", "symbol"]
    anchor = observations[observations.weeks.eq(0)].set_index(keys)
    refs = observations[observations.state.eq("quiet")]
    assert refs.weeks.gt(0).all()
    group = refs.groupby(keys)
    df = orders.set_index(keys)[["gross_bp", "net_bp", "stress_bp"]].copy()
    assert df.index.is_unique and anchor.index.equals(df.index)
    df["spy_bp"] = anchor.spy_bp
    df["references"] = group.size().reindex(df.index, fill_value=0)
    df["prior_bp"] = group.asset_bp.mean()
    df["prior_spy_bp"] = group.spy_bp.mean()
    usable = df.references.ge(2) & anchor.state.eq("signal") & df.net_bp.notna() & df.stress_bp.notna()
    df["matched"] = usable.astype(int)
    df["market_bp"] = (df.spy_bp-df.prior_spy_bp).where(usable)
    for variant in ["gross", "net", "stress"]:
        df[variant+"_timing_bp"] = (df[variant+"_bp"]-df.prior_bp).where(usable)
        df[variant+"_adjusted_bp"] = df[variant+"_timing_bp"]-df.market_bp
    return df.reset_index()


def summarize(comparisons):
    records = []
    for rule, full in comparisons.groupby("rule", sort=True):
        periods = full.date.dt.strftime("%Y-%m")
        for period, group in [("overall", full), *full.groupby(periods, sort=True)]:
            use = group.loc[group.matched.eq(1)]
            record = dict(rule=rule, month=period, events=len(group), matched=len(use),
                          signal_net_bp=use.net_bp.mean(), prior_bp=use.prior_bp.mean(),
                          spy_change_bp=use.market_bp.mean(),
                          unmatched_net_bp=group.loc[group.matched.eq(0), "net_bp"].mean())
            for variant in ("gross", "net", "stress"):
                record[variant+"_timing_bp"] = use[variant+"_timing_bp"].mean()
                record[variant+"_adjusted_bp"] = use[variant+"_adjusted_bp"].mean()
            for field in ("net_bp", "net_adjusted_bp"):
                y = use[field]
                record["ex_best_"+field] = y.drop(y.nlargest(1).index).mean()
                rest = [y.loc[periods.loc[y.index].ne(label)].mean()
                        for label in sorted(periods[use.index].unique())]
                record["omit_month_min_"+field] = min(rest) if len(rest) > 1 else np.nan
                record["omit_month_max_"+field] = max(rest) if len(rest) > 1 else np.nan
            records.append(record)
    return pd.DataFrame(records)


def measurements(wide, dates, detail):
    mode = np.where(detail.rule.eq("M.QQQ"), "calendar", "pooled")
    members = detail.loc[detail.signal.eq(mode) & detail.timing.eq("pooled") &
                         detail.period.eq("extension") & detail.rule.isin(RULES)]
    orders = members.sort_values(["rule", "date", "symbol"]).reset_index(drop=True)
    assert sorted(orders.rule.unique()) == sorted(RULES)
    history = observe(orders, states(wide, dates), wide["first"].to_dict())
    compared = compare(orders, history)
    return {"previous": history, "paired": compared, "weekday": summarize(compared)}
