"""Decompose the 29 registered pool comparisons, including days left idle.

Gross and net changes use each independently funded account's beginning
wealth. The attribution adds across dates in arithmetic basis points; it
is not a compounded return or an estimate of causal selection skill.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from fund_rules import load_panel
from ledger import CAL, WINDOWS
from mechanisms import load_trades, WINDOWS_USED
from pools import FUNDS, GROUPS, EQUITY, all_daily
from scoring import OUT, publish
from stats import compounds


def read_net(root, w):
    f = root/("test" if w == "test" else "validate")/w/"daily.csv.gz"
    matrix = pd.read_csv(f, index_col="date", parse_dates=True, float_precision="round_trip")
    daily = matrix.filter(regex="/base$")
    daily.columns = daily.columns.str.split("/").str[0]
    return daily


def per_day(trades, net):
    s = trades.groupby("date", sort=True)
    daily = s.agg(n=("symbol", "size"), gross=("gross", "sum"),
                  dollars=("notional", "sum")).reindex(net.index, fill_value=0.)
    nav = 30_000*(1+net).cumprod().shift(1, fill_value=1.)
    daily["gross"] /= nav
    daily["net"] = net
    daily["cost"] = daily.gross-net
    daily["invested"] = daily.dollars/nav
    daily["funded"] = daily.n > 0
    assert (daily.cost > -1e-10).all()
    return daily


def contribution(window, name, kind, a, b, keep):
    u, v = a.loc[keep], b.loc[keep]
    gap = u.net-v.net
    gross = u.gross-v.gross
    cost = u.cost-v.cost
    np.testing.assert_allclose(gap, gross-cost, atol=1e-10)
    return dict(window=window, pair=name, group=kind, sessions=len(gap),
            lhs_trades=int(u.n.sum()), rhs_trades=int(v.n.sum()),
            lhs_avg_invested_pct=100*u.invested.mean(), rhs_avg_invested_pct=100*v.invested.mean(),
            sum_gross_delta_bp=1e4*gross.sum(), sum_extra_cost_bp=1e4*cost.sum(),
            sum_net_delta_bp=1e4*gap.sum(), mean_net_delta_bp=1e4*gap.mean(),
            median_net_delta_bp=1e4*gap.median(), lhs_return_pct=100*compounds(u.net),
            rhs_return_pct=100*compounds(v.net))


def compare(trades, net, w, pairs):
    days = {k: per_day(trades[trades.rule == k], net[k]) for k in net}
    out = []
    overlap = []
    for label in pairs:
        left, right = label.split(" vs ")
        a, b = days[left], days[right]
        flags = {"all": np.ones(len(a), dtype=bool), "both": a.funded & b.funded,
                 "left_only": a.funded & ~b.funded, "right_only": ~a.funded & b.funded,
                 "neither": ~a.funded & ~b.funded}
        x, y = [set(zip(df.date, df.symbol, strict=True))
                for df in (trades[trades.rule == left], trades[trades.rule == right])]
        both = x & y
        overlap.append(dict(window=w, pair=label, left=len(x), right=len(y), common=len(both),
                    union=len(x | y), trade_jaccard_pct=100*len(both)/len(x | y) if x | y else np.nan))
        rows = [contribution(w, label, key, a, b, mask) for key, mask in flags.items()]
        for k in ("sessions", "lhs_trades", "rhs_trades", "sum_net_delta_bp", "sum_gross_delta_bp"):
            np.testing.assert_allclose(rows[0][k], sum(x[k] for x in rows[1:]), atol=1e-8)
        out.extend(rows)
    return out, overlap


def fund_bad_days(panel):
    """Diagnostic flags, never filters. No intraday outcome used for trading."""
    dates = CAL.dates[:panel.end]
    actions = all_daily()
    flags, totals = [], []
    for s in FUNDS:
        a = actions[s]
        daily = a.reindex(dates)
        b = panel.quotes[s]
        scale = (a.split.iloc[::-1].cumprod().iloc[::-1]/a.split).reindex(dates)
        if s == "IWF":
            scale *= 4.
        exact = (b.close[:, 389]/(daily.close*scale)-1)*1e4
        opening = (b.open[:, 0]/(daily.open*scale)-1)*1e4
        coverage = np.isfinite(b.close).sum(axis=1)
        # Historical action factors cancel in the value ratio. Intraday
        # turnover excludes pre/post-market and the 16:00 timestamp.
        rth = np.nansum(b.close*b.volume, axis=1)
        ratio = (rth/(daily.close*daily.volume)).where((daily.volume > 0) & (coverage > 0))*100
        for w in WINDOWS_USED:
            start, end = WINDOWS[w]
            full = (dates >= start) & (dates <= end) & CAL.full[:panel.end]
            x = exact[full].abs()
            first = opening[full].abs()
            price_pair = np.isfinite(b.close[full, 0]) & np.isfinite(b.close[full, 59])
            before = np.isfinite(b.close[full, :30]).all(axis=1)
            totals.append(dict(symbol=s, window=w, days=int(full.sum()),
                full_390=int((coverage[full] == 390).sum()), full_first_30=int(before.sum()),
                breadth_pair=int(price_pair.sum()), available_minutes=int(coverage[full].sum()),
                value_pairs=int(ratio[full].count()), value_ratio_p10_pct=ratio[full].quantile(.10),
                value_ratio_median_pct=ratio[full].median(), value_ratio_p90_pct=ratio[full].quantile(.90),
                value_ratio_outside_20_120_count=int(((ratio[full] > 120) | (ratio[full] < 20)).sum()),
                open_pair=int(first.count()), med_open_bp=first.median(), gt1_open=int((first > 100).sum()),
                close_pair=int(x.count()), med_close_bp=x.median(), gt1_close=int((x > 100).sum())))
        bad = ((exact.abs() > 100) | (opening.abs() > 100)) & (dates >= "2015-01-01")
        for i in np.flatnonzero(bad):
            flags.append(dict(symbol=s, date=dates[i], open_gap_bp=opening.iat[i],
                              close_gap_bp=exact.iat[i], observed_bars=coverage[i]))
    return pd.DataFrame(flags), pd.DataFrame(totals)


def quality_effect(trades, net, w, flagged):
    # A daily close usually contains the auction; the last continuous
    # minute does not. A large gap is a check, never proof the bar is wrong.
    left = trades.merge(flagged, on=["date", "symbol"], how="left", validate="m:1")
    out = []
    for k in net:
        sample = left[left.rule == k]
        use = sample.open_gap_bp.abs().gt(100) | sample.close_gap_bp.abs().gt(100)
        uncertain = sample[use]
        lost = uncertain.groupby("date").contribution.sum().reindex(net.index, fill_value=0.)
        out.append(dict(window=w, rule=k, fills=len(sample), flagged=len(uncertain),
            flagged_usd=uncertain.pnl.sum(), ex_flagged_pct=100*compounds(net[k]-lost)))
    return out


def breadth(panel, trades, net, w):
    dates = CAL.dates[:panel.end]
    # Only observations known before 10:30. Never condition on actual fills.
    full = np.ones(len(dates), dtype=bool)
    for symbol in EQUITY:
        b = panel.quotes[symbol]
        full &= (np.isfinite(b.close[:, 0]) & np.isfinite(b.close[:, 59]) &
                 (np.nansum(b.volume[:, 55:60], axis=1) >= 100))
    active = np.logical_and.reduce([panel.quotes[s].close[:, 59] > panel.quotes[s].close[:, 0]
                                    for s in GROUPS["core"]])
    has_signal = net.index.isin(dates[active & CAL.full[:panel.end]])
    complete = net.index.isin(dates[full])
    rows = []
    for name in sorted(k for k in net if k.startswith("B.")):
        sample = trades[trades.rule == name]
        assert sample.date.isin(net.index[has_signal]).all()
        for kind, keep in [("signal", has_signal), ("all_quotes", has_signal & complete),
                           ("some_missing", has_signal & ~complete)]:
            use = net.index[keep]
            picks = sample[sample.date.isin(use)]
            rows.append(dict(window=w, rule=name, group=kind, signals=len(use), trades=len(picks),
                        outside_core=int((picks.group != "core").sum()), gross_bp=picks.gross_bp.mean(),
                        net_bp=picks.net_bp.mean(), total_pct=100*compounds(net.loc[keep, name])))
    return rows


def run(root=OUT):
    dest = root/"test"
    pairs = pd.read_csv(dest/"test/paired.csv").rule
    assert len(pairs) == 29
    panel = load_panel(WINDOWS["test"][1])
    flagged, totals = fund_bad_days(panel)
    publish(flagged, dest/"price_flags.csv")
    publish(totals, dest/"price_coverage.csv")
    trades = load_trades(root, WINDOWS_USED)
    effects, overlap, flags, quotes = [], [], [], []
    for w in WINDOWS_USED:
        own = trades[trades.window == w]
        net = read_net(root, w)
        diff, hit = compare(own, net, w, pairs)
        effects.extend(diff)
        overlap.extend(hit)
        flags.extend(quality_effect(own, net, w, flagged))
        quotes.extend(breadth(panel, own, net, w))
    publish(pd.DataFrame(effects), dest/"pool_effect.csv")
    publish(pd.DataFrame(overlap), dest/"pool_overlap.csv")
    publish(pd.DataFrame(flags), dest/"price_impact.csv")
    publish(pd.DataFrame(quotes), dest/"breadth_quotes.csv")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    run(**vars(cli.parse_args()))
