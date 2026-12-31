"""Diagnostic only: replace the SEC issuer screen, holding the X rule fixed.

Freeze a whole quarter's roster at the last trading day of q-3. Historical
reference data may have been corrected subsequently. The ex-post stock
labels used for auditing never enter selection, sizing or replay.
"""
import argparse
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from bars import MONTHS
from inputs import CACHE
from issuers import sp_members
from ledger import CAL, CASES, WINDOWS, Plan, prepare, replay
from mechanisms import WINDOWS_USED
from midas_io import last_names, period_days, read_quarter
from panels import decisions, read_panel
from pool_effect import read_net
from pools import FUNDS
from scoring import OUT, evaluate, infer, publish
from stats import compounds, holm
from stock_rules import STOCKS, Panel, choose, history, levels, records

MAP = {"X.midas": "X.sec", "X.midas_ex": "X.ex"}
KEYS = ["window", "date", "rule", "symbol"]


@lru_cache(maxsize=2)
def frozen(q):
    names, last = last_names(q-3)
    assert last == period_days(q-3)[-1] and last < (q-2).start_time
    assert (q.start_time-last).days >= 180
    return names.difference(FUNDS), last


def month_signals(month, market):
    q = pd.Period(month, "M").asfreq("Q")
    names, cutoff = frozen(q)
    raw, past, days = history(month)
    assert (CAL.dates[days].to_period("Q") == q).all()
    # Independent pandas implementation of the X liquidity and volume
    # screens. The current row is never included in the rolling medians.
    def baseline(z):
        df = pd.DataFrame(z, index=past, columns=names)
        return df.shift(1).rolling(20, min_periods=16).median().loc[days].to_numpy()
    prior = baseline(levels(raw, past, names, "dollars"))
    sales = levels(raw, past, names, "dv15")
    usual = baseline(sales)
    common = market.columns.intersection(names)
    sp = np.zeros_like(prior, bool)
    sp[:, names.get_indexer(common)] = market[common].to_numpy()[days]
    tape = records(month, "opening")
    tape = tape[tape.symbol.isin(names)].set_index(["i", "symbol"], verify_integrity=True)
    view = tape[["c4", "o0", "h5", "c14", "cap15"]].reset_index()
    a, b = np.searchsorted(days, view.i), names.get_indexer(view.symbol)
    assert np.all(days[a] == view.i.values) and (b >= 0).all()
    liquid = prior >= 20e6
    current = sales[-len(days):][a, b]
    view["rv"] = current/usual[a, b]
    view["eligible"] = liquid[a, b] & (current >= 500_000) & view.c14.ge(10.) & view.cap15.ge(1)
    view["sp"] = sp[a, b]
    breakout = view.eligible & view.c4.gt(view.o0) & view.c14.gt(view.h5) & view.rv.ge(2)
    result, checks = {}, []
    for key, base in MAP.items():
        ex = base == "X.ex"
        keep = breakout & (~view.sp if ex else True)
        chosen = choose(view, keep, view.rv)
        plans = [Plan(int(view.at[j, "i"]), view.at[j, "symbol"], 15, 16, 385, view.at[j, "c14"],
                      int(view.at[j, "cap15"]), float(score), "stock", "", prior[a[j], b[j]])
                 for j, score in chosen.score.items()]
        result[key] = plans
        checks.append(dict(month=month, rule=key, source_quarter=str(q-3), roster_date=cutoff,
                           listed=len(names), sessions=len(days),
                           liquid=int((liquid & (~sp if ex else True)).sum()),
                           opening=int((view.eligible & (~view.sp if ex else True)).sum()),
                           candidates=int(keep.sum()), signals=len(chosen)))
    panel = Panel(view, tape, None, None, None, None)
    return {k: prepare(p, panel.observe) for k, p in result.items()}, checks


def build(through):
    source = {key: [] for key in MAP}
    audit = []
    mkt = sp_members()
    for month in MONTHS[1:]:
        if month > through:
            break
        panel, stats = month_signals(month, mkt)
        for key in MAP:
            source[key].extend(panel[key])
        audit.extend(stats)
        if month.endswith("-12"):
            print(month, "checked", flush=True)
    return source, pd.DataFrame(audit)


def comparison(rows, existing, n, field):
    # Three fixed ETF references also appear among 156 diagnostics.
    # Preserve the frozen multiplicity and identify tests by (family, rule).
    retained = ["rule", "family", "daily_bp", "p", "p5", "p60"]
    total = pd.concat([existing[retained], rows[retained]], ignore_index=True)
    assert len(total) == n and not total.duplicated(["family", "rule"]).any()
    for col in ["p", "p5", "p60"]:
        total[f"{col}_holm_{n}"] = holm(total[col].to_numpy())
    total["comparison"] = field
    return total


def coverage(period, population):
    """External denominator for coverage, computed after simulated trades.

    Absence of a minute record can also mean no trade or a code change.
    Never pass the contemporaneous file or labels back to the screener.
    """
    snapshot = population.loc[population.stock].copy()
    i = CAL.dates.get_indexer(snapshot.date)
    if (i < 0).any():
        raise ValueError(period)
    snapshot = snapshot[CAL.full[i]].copy()
    names, _ = frozen(period)
    months = pd.period_range(period.asfreq("M", "start"), period.asfreq("M", "end"), freq="M")
    tables = []
    for m in months:
        fields = records(str(m), "daily")
        fields["date"] = CAL.dates[fields.i]
        tables.append(fields[["date", "symbol", "minutes", "dv15", "close"]])
    prices = pd.concat(tables, ignore_index=True)
    t = snapshot.merge(prices, on=["date", "symbol"], how="left", validate="1:1")
    t["simple"] = t.symbol.str.fullmatch(r"[A-Z]{1,5}")
    t["roster"] = t.symbol.isin(names)
    t["observed"] = t.minutes.notna()
    t["opening"] = t.dv15.notna()
    t["sufficient"] = t.minutes.ge(300)
    t["tail"] = t.close.notna()
    t["month"] = t.date.dt.strftime("%Y-%m")
    return t.groupby(["month", "cap_rank", "simple"]).agg(
        symbol_days=("date", "size"), prior_roster=("roster", "sum"),
        any_bars=("observed", "sum"), early=("opening", "sum"),
        minutes_ge300=("sufficient", "sum"), last_minute=("tail", "sum")).reset_index()


def labels(trades, audit=None):
    """Join contemporary and six-month labels only after all fills exist."""
    from midas_io import CAL as longer
    d = trades[["date", "symbol"]].drop_duplicates().reset_index(drop=True)
    ix = longer.dates.searchsorted(d.date+pd.DateOffset(months=6), side="right")-1
    d["later"] = longer.dates[ix]
    assert (d.later > d.date).all() and (d.later-d.date).dt.days.between(175, 185).all()
    needed = pd.concat([d[["symbol", key]].rename(columns={key: "date"})
                        for key in ("date", "later")]).drop_duplicates()
    parts = []
    for period, group in needed.groupby(needed.date.dt.to_period("Q")):
        sel = read_quarter(period)
        if audit is not None and period <= pd.Period("2026Q1"):
            audit.append(coverage(period, sel))
        parts.append(group.merge(sel, on=["date", "symbol"], how="left", validate="1:1"))
    result = pd.concat(parts, ignore_index=True)
    result["kind"] = np.select([result.stock.eq(True), result.stock.eq(False)],
                               ["stock", "other"], default="absent")
    result["cap_rank"] = result.cap_rank.fillna(-1).astype(int)
    use = ["date", "symbol", "kind", "cap_rank"]
    d = d.merge(result[use], on=["date", "symbol"], how="left", validate="1:1")
    d = d.merge(result[use[:-1]].rename(columns={"date": "later", "kind": "later_kind"}),
                on=["later", "symbol"], how="left", validate="m:1")
    assert not d[["kind", "later_kind"]].isna().any().any()
    return trades.merge(d, on=["date", "symbol"], how="left", validate="m:1")


def by_group(table, matrix):
    records = []
    for (period, k), group in table.groupby(["window", "rule"]):
        net = matrix[period][k]
        current = group.kind.eq("stock")
        types = {"all": np.ones(len(group), bool), "stock": current,
                 "ticker_absent": group.kind.eq("absent"), "other": group.kind.eq("other"),
                 "stock_then_stock": current & group.later_kind.eq("stock"),
                 "stock_then_missing": current & group.later_kind.ne("stock")}
        for label, keep in list(types.items())+[
                (f"cap_{i}", current & group.cap_rank.eq(i)) for i in [-1, *range(1, 11)]]:
            x = group.loc[keep]
            impact = x.groupby("date").contribution.sum().reindex(net.index, fill_value=0.)
            records.append(dict(window=period, rule=k, sample=label, trades=len(x),
                tickers=x.symbol.nunique(), pnl=x.pnl.sum(), gross_bp=x.gross_bp.mean(),
                net_bp=x.net_bp.mean(), share_bp=impact.sum()*1e4,
                ex_group_pct=100*compounds(net-impact)))
    return pd.DataFrame(records)


def set_overlap(source, original):
    results = []
    # All common stock-day decisions should have identical input prices,
    # relative turnover (R), liquidity and both fill clocks.
    for k, ref in MAP.items():
        old = {(o.plan.day, o.plan.symbol): o for o in original[ref]}
        for item in source[k]:
            v = item.plan
            if (v.day, v.symbol) in old:
                match = old[v.day, v.symbol]
                y = match.plan
                assert (v.liquidity, v.score, v.reference, v.cap) == (y.liquidity, y.score, y.reference, y.cap)
                for a, b in ((item.base, match.base), (item.late, match.late)):
                    np.testing.assert_equal([a.buy, a.sell, a.sold, a.buy_volume, a.sell_volume],
                                            [b.buy, b.sell, b.sold, b.buy_volume, b.sell_volume])
    for w in WINDOWS_USED:
        start, end = WINDOWS[w]
        for k, ref in MAP.items():
            def keylist(plans):
                return {(o.plan.day, o.plan.symbol) for o in plans
                        if pd.Timestamp(start) <= CAL.dates[o.plan.day] <= pd.Timestamp(end)}
            old, new = keylist(original[ref]), keylist(source[k])
            results.append(dict(window=w, rule=k, reference=ref, existing=len(old), signals=len(new),
                         shared=len(old & new), additional=len(new-old), lost=len(old-new),
                         jaccard=len(old & new)/len(old | new) if old or new else np.nan))
    return pd.DataFrame(results)


def contribution_bridge(table, net):
    """Daily simple-return difference, segmented by *filled* positions."""
    out = []
    for period in WINDOWS_USED:
        own = table[table.window.eq(period)]
        for name, anchor in MAP.items():
            cols = ["date", "symbol", "contribution", "pnl"]
            new = own.loc[own.rule.eq(name), cols]
            old = own.loc[own.rule.eq(anchor), cols]
            paired = new.merge(old, on=["date", "symbol"], how="outer", validate="1:1",
                               suffixes=("_new", "_old"), indicator=True)
            total = 0.
            for code, tag in [("both", "same_fill"), ("left_only", "new_fill"), ("right_only", "lost_fill")]:
                x = paired[paired._merge == code]
                # Shared equities may still differ in size because of
                # prior signals, fees, compounding and cash settlement.
                extra = float(x.contribution_new.sum()-x.contribution_old.sum())
                total += extra
                out.append(dict(window=period, rule=name, reference=anchor, type=tag,
                                positions=len(x), days=x.date.nunique(),
                                new_pnl_usd=x.pnl_new.sum(), old_pnl_usd=x.pnl_old.sum(),
                                new_sum_bp=x.contribution_new.sum()*1e4,
                                old_sum_bp=x.contribution_old.sum()*1e4, difference_bp=extra*1e4))
            np.testing.assert_allclose(total, (net[period][name]-net[period][anchor]).sum(), atol=1e-10)
    return pd.DataFrame(out)


def prefix(source):
    table = decisions(source, WINDOWS["validate"][1])
    table["base_develop_pct"] = [evaluate(replay(source[k], 3, "develop"))["total_pct"] for k in table.rule]
    table["base_validation_pct"] = [evaluate(replay(source[k], 3, "validate"))["total_pct"] for k in table.rule]
    return table


def run(root=OUT, validation=False):
    if validation:
        subset, _ = build("2022-12")
        file = root/"midas_prefix.csv"
        if not file.exists():
            publish(prefix(subset), file, precision="%.14g")
        pd.testing.assert_frame_equal(pd.read_csv(file), prefix(subset), rtol=1e-10)
        return
    scope = root/"test"
    source, audit = build("2026-03")
    expected = pd.read_csv(OUT/"midas_prefix.csv")
    pd.testing.assert_frame_equal(prefix(source), expected, rtol=1e-10)
    publish(prefix(source), root/"midas_prefix.csv", precision="%.14g")
    publish(audit, scope/"midas_rosters.csv")
    main = read_panel(CACHE/"runs"/"test"/"primary.parquet")
    publish(set_overlap(source, main), scope/"midas_overlap.csv")
    summaries, trades, missed, days = [], [], [], []
    net = {w: read_net(root, w) for w in WINDOWS_USED}
    for w in WINDOWS_USED:
        monthly = {}
        for key, obs in source.items():
            for case in CASES:
                book = replay(obs, 3, w, case)
                summaries.append(dict(window=w, rule=key, scenario=case, **evaluate(book)))
                monthly[f"{key}/{case}"] = book.daily.ret
                if case == "base":
                    net[w][key] = book.daily.ret
                    trades.append(book.trades.assign(rule=key, window=w))
                    missed.append(book.missed.assign(rule=key, window=w))
        days.append(pd.DataFrame(monthly).assign(window=w).reset_index(names="date"))
    publish(pd.DataFrame(summaries), scope/"midas_accounts.csv", precision="%.14g")
    publish(pd.concat(days, ignore_index=True), scope/"midas_daily.csv.gz", precision="%.16g")
    book = pd.concat(trades, ignore_index=True)
    publish(book.drop(columns=["notional", "liquidity", "score"]), scope/"midas_trades.csv.gz",
            precision="%.12g")
    publish(pd.concat([m for m in missed if len(m)] or missed[:1], ignore_index=True), scope/"midas_missed.csv")
    holdings = [book]
    for w in WINDOWS_USED:
        file = "test" if w == "test" else "validate"
        other = pd.read_parquet(CACHE/"runs"/file/f"{w}_ledger.parquet")
        holdings.append(other[other.rule.isin(STOCKS)].assign(window=w))
    all_trades = pd.concat(holdings, ignore_index=True)
    publish(contribution_bridge(all_trades, net), scope/"midas_effect.csv")
    quality = []
    t = labels(all_trades, quality)
    table = pd.concat(quality, ignore_index=True)
    assert table.month.nunique() == 135
    publish(table, scope/"midas_coverage.csv")
    assert not t.duplicated(KEYS).any()
    publish(t[KEYS+["kind", "cap_rank", "later", "later_kind"]], scope/"midas_class.csv.gz")
    publish(by_group(t, net), scope/"midas_groups.csv")
    extra = infer({key: net["test"][key] for key in MAP}, "coverage")
    diffs = infer({f"{k} vs {v}": net["test"][k]-net["test"][v] for k, v in MAP.items()}, "paired")
    levels = comparison(extra, pd.read_csv(scope/"test"/"inference.csv"), 200, "level")
    change = comparison(diffs, pd.read_csv(scope/"test"/"paired.csv"), 31, "difference")
    publish(levels, scope/"midas_200.csv", precision="%.14g")
    publish(change, scope/"midas_31.csv", precision="%.14g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    cli.add_argument("--validation", action="store_true")
    run(**vars(cli.parse_args()))
