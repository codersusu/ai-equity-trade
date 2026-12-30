"""Non-selective mechanism checks registered after training but before holdout."""
from pathlib import Path
import numpy as np
import pandas as pd

from account import replay, Scenario
from market import (OUT, RAW, Intent, FUNDS, MinuteBook, screen_history, spy_history,
                    stock_history, prior_and_close, yahoo)
from signals import screens
from stats import circular, compounds, performance

LEDGERS = Path(".cache/ledgers")


def closing_bridge(cal, b):
    # Raw returns on common days, avoiding an ex-post resampling of trigger thresholds.
    days = cal.dates
    prior, official = prior_and_close("SPY", days)
    out = []
    for key, start, end in [("early", "2007-01-01", "2013-12-31"),
                            ("middle", "2014-01-01", "2019-12-31"),
                            ("holdout", "2020-01-02", "2026-03-31")]:
        universe = cal.full & (days >= start) & (days <= end)
        windows = {
            "1530_last_print": b.close[:, 389]/b.open[:, 360]-1,
            "1530_daily_close": official/b.open[:, 360]-1,
            "1531_1555": b.open[:, 385]/b.open[:, 361]-1,
        }
        for rule, k in [("A.G", 29), ("A.H", 359)]:
            x = b.close[:, k]/prior - 1
            keep = universe & np.isfinite(x) & np.isfinite(list(windows.values())).all(0)
            for tag, y in windows.items():
                pos, neg = keep & (x > 0), keep & (x < 0)
                spread = (y[pos].mean()-y[neg].mean())*1e4
                out.append(dict(rule=rule, period=key, window=tag, days=int(keep.sum()),
                                positive=int(pos.sum()), negative=int(neg.sum()),
                                after_positive_bp=1e4*y[pos].mean(),
                                after_negative_bp=1e4*y[neg].mean(), difference_bp=spread,
                                unconditional_bp=1e4*y[keep].mean(),
                                correlation=np.corrcoef(x[keep], y[keep])[0, 1]))
    pd.DataFrame(out).to_csv(OUT/"closing_bridge.csv", index=False, float_format="%.6f")


def mark_return(b, index, s, price, timing):
    o = Intent(index, s, 60, 60, 385, price)
    buy = b.fill(o, True, timing)
    if not buy:
        return np.nan
    sell = b.fill(o, False, timing)
    return sell.price/buy.price - 1 if not sell.outage else np.nan


def breadth_attribution(b):
    days = b.cal.dates
    name = sorted(FUNDS)
    decisions = {o.day: o.symbol for o in screens(b)["B.S"]}
    r = np.full((len(days), len(name)), np.nan)
    for j, s in enumerate(name):
        ref = b.prior(s, 60)
        for i in np.flatnonzero(b.cal.full & (days >= "2024-01-01") & np.isfinite(ref)):
            r[i, j] = mark_return(b, i, s, ref[i], "base")
    complete = np.isfinite(r).all(1)
    triggered = complete & np.isin(np.arange(len(days)), list(decisions))
    top = np.array([r[i, name.index(s)] if s else np.nan
                    for i, s in enumerate(map(decisions.get, range(len(days))))])
    eq = r.mean(1)
    stats = []
    for period in ["holdout", 2024, 2025, 2026]:
        ok = (days >= "2024-01-01") if period == "holdout" else days.year == period
        common, active = complete & ok, triggered & ok
        effect = np.where(active, top-eq, 0.)[ok]
        paired = circular(effect)
        stats.append(dict(period=period, common=int(common.sum()), triggered=int(active.sum()),
                          eq_all_bp=eq[common].mean()*1e4, eq_active_bp=eq[active].mean()*1e4,
                          winner_bp=top[active].mean()*1e4, pick_bp=1e4*(top[active]-eq[active]).mean(),
                          daily_pick_bp=effect.mean()*1e4, pick_low_bp=paired["low_bp"],
                          pick_high_bp=paired["high_bp"]))
    pd.DataFrame(stats).to_csv(OUT/"strength_attribution.csv", index=False, float_format="%.7g")
    daily = pd.read_csv(LEDGERS/"B.S_holdout_daily.csv", parse_dates=["date"]).set_index("date")
    trades = pd.read_csv(LEDGERS/"B.S_holdout_trades.csv", parse_dates=["date"]).set_index("date")
    special = pd.Timestamp("2025-04-09")
    print("B.S April 9", daily.loc[special, "ret"], "without",
          compounds(daily.ret.drop(special)), "observed worst excursion", trades.mae_bp.min())


def alternative_feed(b, cal, c):
    names = sorted(FUNDS)
    bd = b.cal.dates.get_indexer(cal.dates)
    assert (bd >= 0).all()
    # Make the same 09:31, 10:30 observations using the two preceding bar closes.
    left = np.column_stack([b.prior(s, 1)[bd] for s in names])
    right = np.column_stack([b.prior(s, 60)[bd] for s in names])
    returns_b = right/left-1
    returns_c = np.column_stack([c[s].close[:, 59]/c[s].close[:, 0]-1 for s in names])
    trigger_b = (returns_b > 0).all(1)
    trigger_c = (returns_c > 0).all(1)
    shared = np.isfinite(returns_b).all(1) & np.isfinite(returns_c).all(1) & cal.full
    both = shared & trigger_b & trigger_c
    chosen = returns_b.argmax(1)
    same = both & (chosen == returns_c.argmax(1))
    gross_b, gross_c = [], []
    for i in np.flatnonzero(same):
        s = names[chosen[i]]
        rb = mark_return(b, bd[i], s, right[i, chosen[i]], "late")
        rc = c[s].open[i, 386]/c[s].open[i, 61]-1
        if np.isfinite(rb+rc):
            gross_b.append(rb)
            gross_c.append(rc)
    # Independent decisions and unpaired outcomes; identical sample window.
    cb = MinuteBook(cal, c)
    orders = [Intent(i, names[j], 60, 61, 386, c[names[j]].close[i, 59])
              for i, j in enumerate(returns_c.argmax(1)) if trigger_c[i] and cal.full[i]]
    tc = replay(cb, orders, cal.dates[0], cal.dates[-1])
    tb = replay(b, screens(b)["B.S"], cal.dates[0], cal.dates[-1], Scenario("60s", timing="late"))
    diff = np.subtract(gross_b, gross_c)
    row = dict(first=cal.dates[0], last=cal.dates[-1], full=int(cal.full.sum()),
               joint_observable=int(shared.sum()), trigger_B=int((shared & trigger_b).sum()),
               trigger_C=int((shared & trigger_c).sum()), both=int(both.sum()),
               same_pick=int(same.sum()), both_fills=len(diff),
               signal_match_pct=100*(trigger_b[shared] == trigger_c[shared]).mean(),
               mean_B_bp=np.mean(gross_b)*1e4, mean_C_bp=np.mean(gross_c)*1e4,
               median_abs_gap_bp=np.median(abs(diff))*1e4, p95_abs_gap_bp=np.quantile(abs(diff),.95)*1e4,
               full_B_trades=len(tb.trades), full_C_trades=len(tc.trades),
               full_B_net_pct=100*compounds(tb.daily.ret), full_C_net_pct=100*compounds(tc.daily.ret))
    pd.DataFrame([row]).to_csv(OUT/"strength_sources.csv", index=False, float_format="%.7g")


def main():
    a, ab, _ = spy_history()
    closing_bridge(a, ab["SPY"])
    b = screen_history()
    breadth_attribution(b)
    ccal, cb, _ = stock_history()
    alternative_feed(b, ccal, cb)


if __name__ == "__main__":
    main()
