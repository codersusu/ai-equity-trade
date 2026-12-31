"""Stock market coverage, financial-event lineage and sensitivity.

Any terminal membership or issuer information is joined AFTER selection,
solely for measuring survivorship and concentration. Recovered documents
and Form 4 precision are counterfactual checks on four original rules.
"""
import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from bars import MONTHS
from daily_cross import CrossCheck
import industry_match
from inputs import CACHE
from issuers import (DAYS, ORD, buy_events, events_for, load_issuers, next_trade,
                     overnight)
from ledger import WINDOWS, replay
from mechanisms import WINDOWS_USED, load_trades
from panels import read_panel
from pool_effect import read_net
from scoring import OUT, publish
from eps_precision import Precision
from stats import compounds
from stock_rules import (STOCKS, choose, day_records, decision, masks, observe_month,
                         prepare_month)

AFFECTED = ["N.up", "N.down", "N.break", "N.buy"]
END = WINDOWS["test"][1]


def corrected_events(src, replacements):
    lookup = src.identity
    extra = pd.read_csv(OUT/"recovered.csv")
    assert extra.equal.eq(1).all() and extra.item_202.eq(1).all()
    extra["local"] = pd.to_datetime(extra.detail_et)
    extra["vendor_symbol"], extra["ticker_confidence"] = "", ""
    raw = overnight(extra)
    additions, _ = events_for(raw, "results", lookup, len(DAYS))
    # Preserve the accession/date map. Only substitute amounts inside the
    # audited band where XML and bulk agree on issuer, ownership and date.
    buys = buy_events(END, minimum=0)
    eligible = replacements[(replacements.status == "ok") & replacements.date_ok.eq(1)
                            & replacements.issuer_flag_ok.eq(1)].set_index("accession")
    assert eligible.index.is_unique and eligible.index.isin(buys.accession).all()
    current = buys.set_index("accession").loc[eligible.index]
    np.testing.assert_allclose(current.score, eligible.bulk_usd, rtol=0., atol=.001)
    buys["score"] = buys.accession.map(eligible.xml_usd).fillna(buys.score)
    corrected, _ = events_for(next_trade(buys[buys.score >= 100000]), "buy", lookup, len(DAYS))
    actual = src.events[src.events.kind == "results"]
    new_results = pd.concat([actual, additions], ignore_index=True).drop_duplicates(["i", "symbol"])
    union = pd.concat([new_results, corrected], ignore_index=True)
    return union, additions


def alternate(panel, edit):
    x = panel.info.copy().set_index(["i", "symbol"])
    for kind in ("buy", "results"):
        z = edit[edit.kind == kind].set_index(["i", "symbol"])
        x[kind] = z.accession.reindex(x.index)
        x[kind+"_score"] = z.score.reindex(x.index)
    x = x.reset_index()
    variations = {}
    keep = masks(x)
    for name in AFFECTED:
        ok, score = keep[name]
        picked = choose(x, ok, score)
        variations[name] = [decision(x, j, v, name) for j, v in picked.score.items()]
    return observe_month(panel, variations)


def correction_impact(main, changed, windows=WINDOWS_USED, names=AFFECTED):
    out = []
    for w in windows:
        for name in names:
            a = replay(main[name], 3, w)
            b = replay(changed[name], 3, w)
            before, after = [set(zip(t.trades.date, t.trades.symbol, strict=True)) for t in (a, b)]
            old, new = (compounds(t.daily.ret)*100 for t in (a, b))
            out.append(dict(window=w, rule=name, original_signals=a.daily.orders.sum(),
                corrected_signals=b.daily.orders.sum(), removed=len(before-after), added=len(after-before),
                original_pct=old, corrected_pct=new, delta_ppt=new-old,
                original_net_usd=a.trades.pnl.sum(), corrected_net_usd=b.trades.pnl.sum()))
    return pd.DataFrame(out)


def evidence(table, issues, final_trading, closing_sp):
    # For symbols with multiple CIKs across history, report the actual
    # decision-day CIK rather than merging all exposures by symbol.
    t = table.copy()
    t["not_final_member"] = ~t.symbol.isin(closing_sp)
    t["missing_final_tape"] = ~t.symbol.isin(final_trading)
    t["unmapped"] = t.known.eq(0)
    names, _ = issues.identity.symbols_for(t.known.to_numpy(), np.array([ORD[-1]]))
    t["last_symbol_diff"] = (names != t.symbol) & ~t.unmapped
    t["outside_sp"] = ~t.sp
    t["result_news"] = t.results.notna()
    t["sic2"] = (t.sic//100).astype(int).astype(str).where(t.sic > 0, "Unknown")
    t["issuer"] = ("cik_"+t.known.astype(int).astype(str)).where(~t.unmapped, "Unknown")
    t["high_rv"] = t.rv >= 5
    t["invalid_history"] = t.prior.isna()
    t["high_participation"] = (t.buy_pct > 1) | (t.sell_pct > 1)
    return t


def cohort(t, daily):
    rows, securities = [], []
    for name, g in t.groupby("rule"):
        r = daily[name]
        assert np.isclose(r.sum(), g.contribution.sum())
        for field in ("not_final_member", "missing_final_tape", "last_symbol_diff", "outside_sp",
                      "unmapped", "result_news", "high_rv", "invalid_history", "high_participation"):
            group = g[g[field]]
            impact = group.groupby("date").contribution.sum().reindex(r.index, fill_value=0.)
            rows.append(dict(rule=name, subset=field, all_trades=len(g), subset_trades=len(group),
                  names=group.symbol.nunique(), pnl=group.pnl.sum(), ex_subset_pct=100*compounds(r-impact)))
        for dim in ("sic2", "issuer"):
            for key, group in g.groupby(dim, sort=True):
                impact = group.groupby("date").contribution.sum().reindex(r.index, fill_value=0.)
                securities.append(dict(rule=name, dimension=dim, name=key, trades=len(group),
                        tickers=group.symbol.nunique(), net_usd=group.pnl.sum(),
                        contribution_bp=1e4*group.contribution.sum(), ex_group_pct=100*compounds(r-impact)))
    return pd.DataFrame(rows), pd.DataFrame(securities)


def stages(t):
    rows = []
    for (w, rule), x in t.groupby(["window", "rule"]):
        gaps = x.gap.replace([np.inf, -np.inf], np.nan)
        rel = x.rv_sp if rule in ("X.sp", "X.100") else x.rv
        known = x[x.known > 0]
        rows.append(dict(window=w, rule=rule, fills=len(x), days=x.date.nunique(),
              symbols=x.symbol.nunique(), issuers=known.known.nunique(), mapped=len(known),
              multi_symbol_cik=int(known.groupby("known").symbol.nunique().gt(1).sum()),
              multi_cik_symbol=int(known.groupby("symbol").known.nunique().gt(1).sum()),
              distinct_sic2=known.sic2.nunique(), overnight_pairs=gaps.count(),
              median_gap_pct=gaps.median()*100, first15_pairs=x.early.count(),
              median_first15_pct=x.early.median()*100, median_r=rel.median(),
              median_gross_bp=x.gross_bp.median(), mean_gross_bp=x.gross_bp.mean(),
              median_net_bp=x.net_bp.median(), mean_net_bp=x.net_bp.mean(),
              positive_pct=x.pnl.gt(0).mean()*100, news_202=x.result_news.sum(),
              net_usd=x.pnl.sum()))
    return pd.DataFrame(rows)


def announcement_lag(data, src):
    """Lag to last observed overnight 2.02; may not be the same reporting period."""
    events = src.events[src.events.kind == "results"].copy()
    news = events[["cik", "i"]].drop_duplicates().sort_values("i")
    selected = data[data.rule == "N.eps"][["window", "i", "known"]].rename(columns={"known": "cik"})
    paired = pd.merge_asof(selected.sort_values("i"), news.rename(columns={"i": "news_i"}),
                           left_on="i", right_on="news_i", by="cik", direction="backward")
    diff = paired.i-paired.news_i
    paired["same"] = diff.eq(0)
    paired["recent"] = diff.between(1, 20)
    paired["lag"] = diff.where(diff.between(0, 20))
    return paired.groupby("window").agg(fills=("i", "size"), same=("same", "sum"),
              prior_1_20=("recent", "sum"), median_lag_0_20=("lag", "median")).reset_index()


def membership(month, panel):
    x = panel.info
    y = x[x.sec]
    return dict(month=month, symbols=y.symbol.nunique(), ex_symbols=y.loc[~y.sp, "symbol"].nunique(),
              issuer_days=len(y), distinct_issuers=y.known.nunique(),
              r_available=int(y.rv.notna().sum()), r_ge2=int(y.rv.ge(2).sum()),
              no_prior=int(y.prior.isna().sum()), result_days=int(y.results.notna().sum()),
              buy_days=int(y.buy.notna().sum()), eps_days=int(y.eps.notna().sum()))


def sample_evidence(panel, holdings):
    use = ["i", "symbol", "o0", "known", "sic", "sp", "rv", "rv_sp", "gap", "prior",
           "early", "sec", "results", "eps", "buy"]
    out = holdings.merge(panel.info[use], how="left", on=["symbol", "i"], validate="m:1")
    assert out.known.notna().all()
    for name, field in [("N.eps", "eps"), ("N.buy", "buy"), ("N.up", "results"),
                        ("N.down", "results"), ("N.break", "results")]:
        g = out[out.rule == name]
        assert g.sec.all() and g.event.eq(g[field]).all()
    return out


def run(root=OUT):
    dest = root/"test"
    main = read_panel(CACHE/"runs"/"test"/"primary.parquet")
    trades = load_trades(root, WINDOWS_USED)
    trades = trades[trades.rule.isin(STOCKS)].copy()
    trades["i"] = DAYS.get_indexer(trades.date)
    trades["m"] = trades.date.dt.strftime("%Y-%m")
    src = load_issuers(END)
    correction, recovered = corrected_events(src, pd.read_csv(OUT/"form4_cutoff.csv"))
    updated = defaultdict(list)
    monthly, mapped, counts, extra = [], [], [], []
    prices = CrossCheck()
    precision = Precision(src, main)
    slots, matched = industry_match.setup(main), []
    for m in MONTHS[1:]:
        pan = prepare_month(m, src)
        days = pan.stats.i.to_numpy()
        batch = correction[correction.i.isin(days)]
        for label, obs in alternate(pan, batch).items():
            updated[label].extend(obs)
        monthly.append(membership(m, pan))
        mapped.append(sample_evidence(pan, trades[trades.m == m]))
        prices.step(pan, m, mapped[-1])
        precision.step(pan)
        matched.append(industry_match.observe(pan, slots, mapped[-1]))
        y = pan.info[pan.info.sec]
        counts.append(y[["i", "symbol", "known", "sp"]].assign(year=int(m[:4])))
        r = recovered[recovered.i.isin(days)]
        if len(r):
            cols = ["i", "symbol", "floor", "rich", "large", "sec", "rv", "gap", "early"]
            q = r.merge(pan.info[cols], how="left", on=["i", "symbol"], validate="1:1")
            extra.append(q[["accession", *cols]])
        if m.endswith("-12"):
            print(m, "counterfactual decisions recomputed", flush=True)
    annual = pd.concat(counts, ignore_index=True)
    ag = annual.groupby("year").agg(symbol_days=("i", "size"), symbols=("symbol", "nunique"),
                                   distinct_issuers=("known", "nunique"))
    ag["outside_sp"] = annual[~annual.sp].groupby("year").known.nunique()
    ag["days"] = annual.groupby("year").i.nunique()
    publish(ag.reset_index(), dest/"annual_access.csv")
    publish(pd.DataFrame(monthly), dest/"eligible_stocks.csv")
    publish(pd.concat(extra, ignore_index=True), dest/"recovered_eligibility.csv")
    prices.finish(root, main, read_net, correction_impact)
    precision.finish(root, read_net, WINDOWS_USED)
    industry_match.report(matched, dest)
    impact = correction_impact(main, updated)
    publish(impact, dest/"filing_sensitivity.csv")
    last_seen = set().union(*(set(day_records(k).symbol) for k in MONTHS[-3:]))
    terminal = set(src.members.columns[src.members.iloc[-1]])
    joined = evidence(pd.concat(mapped, ignore_index=True), src, last_seen, terminal)
    assert len(joined) == len(trades)
    publish(stages(joined), dest/"stock_profile.csv")
    publish(announcement_lag(joined, src), dest/"eps_news_lag.csv")
    attr, groups = [], []
    for w in WINDOWS_USED:
        a, b = cohort(joined[joined.window == w], read_net(root, w))
        attr.append(a.assign(window=w))
        groups.append(b.assign(window=w))
    publish(pd.concat(attr, ignore_index=True), dest/"stock_cohorts.csv")
    publish(pd.concat(groups, ignore_index=True), dest/"issuer_exposure.csv.gz")
    # Identity keys and news flags, no tape records or raw price levels.
    labels = ["window", "date", "rule", "symbol", "known", "sic", "sp", "result_news",
              "missing_final_tape", "not_final_member", "last_symbol_diff"]
    publish(joined[labels].rename(columns={"known": "cik"}), dest/"stock_links.csv.gz")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    run(**vars(cli.parse_args()))
