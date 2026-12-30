"""Generate full tables or a training-only preview; never search parameters."""
import argparse
from collections import defaultdict

import numpy as np
import pandas as pd
import signals
import world
from account import replay, ALL, BASE, EXTRA
from market import MinuteBook, CACHE, OUT, LAST, spy_history, stock_history, screen_history
from sources import verify
from stats import (BLOCKS, holm, circular, compounds, performance, summarize,
                   concentration)

SPLIT = {
    "A": [("2007-01-01", "2013-12-31"), ("2014-01-01", "2019-12-31"),
          ("2020-01-02", "2026-03-31")],
    "B": [("2020-02-01", "2022-12-31"), ("2023-01-01", "2023-12-31"),
          ("2024-01-02", LAST)],
    "C": [("2025-03-28", "2025-06-30"), ("2025-07-01", "2025-12-31"),
          ("2026-01-02", "2026-09-28")],
    "D": [("2025-01-02", "2025-06-30"), ("2025-07-01", "2025-12-31"),
          ("2026-01-01", LAST)]
}
PERIODS = ["development", "validation", "holdout"]


def stats_by_group(tables, rule, ledger, labels=None):
    t = ledger.trades
    d = ledger.daily
    if t.empty:
        return
    if labels is None:
        labels = pd.read_csv("stocks.csv").set_index("symbol").group.to_dict()
    t = t.assign(group=t.symbol.map(labels).fillna("ETF"))
    for col in ("symbol", "group"):
        for key, g in t.groupby(col):
            part = g.groupby("date").contribution.sum().reindex(d.index, fill_value=0)
            tables["breadth"].append(dict(
                rule=rule, level=col, label=key, n=len(g), active=g.date.nunique(),
                net_bp=g.net_bp.mean(), gross_bp=g.gross_bp.mean(),
                contribution_pct=g.contribution.sum()*100,
                positive_pnl_dollars=g.pnl.clip(lower=0).sum(),
                net_pnl_dollars=g.pnl.sum(),
                without_pct=compounds(d.ret-part)*100))
    exposure = t.notional.sum()
    costs = {c+"_bp": 1e4*t[c].sum()/exposure
             for c in ["gross", "commission", "regulatory", "spread", "slip",
                       "outage_cost", "pnl"]}
    costs.update(mean_minutes=(t.exit_sec-t.entry_sec).mean()/60,
                 gross_mean_usd=t.gross.mean(), net_mean_usd=t.pnl.mean(),
                 net_total_usd=t.pnl.sum(), worst_observed_mae_bp=t.mae_bp.min(),
                 with_gaps=int(t.gaps.gt(0).sum()), worst_exit_delay_s=(t.exit_sec-60*t.exit_plan_min).max(),
                 entry_gt1pct=int(t.entry_participation_pct.gt(1).sum()),
                 exit_gt1pct=int(t.exit_participation_pct.gt(1).sum()),
                 max_entry_pct=t.entry_participation_pct.max(),
                 max_exit_pct=t.exit_participation_pct.max())
    tables["costs"].append(dict(rule=rule, **costs))


def holdout_checks(tables, rule, ledger, runs, validation, labels=None):
    d = ledger.daily
    result = summarize(ledger)
    result.update(concentration(ledger))
    for block in BLOCKS:
        boot = circular(d.ret, block)
        if block == 20:
            result.update(boot)
        tables["uncertainty"].append(dict(rule=rule, block=block, **boot))
    for name, run in runs.items():
        diag = summarize(run)
        tables["stress"].append(dict(rule=rule, scenario=name, **diag))
        if name != "base":
            assert run.daily.index.equals(d.index)
            result[name+"_pct"] = diag["total_pct"]
    if validation is not None:
        result["validation_pct"] = validation
    tables["holdout"].append(dict(rule=rule, **result))
    active = d[d.fills>0]
    for k, subset in [("best", active.nlargest(5, "ret")), ("worst", active.nsmallest(5, "ret"))]:
        for day, obs in subset.iterrows():
            tables["tails"].append(dict(rule=rule, tail=k, date=day, ret_pct=obs.ret*100,
                                        without_day_pct=compounds(d.ret.drop(day))*100))
    # Write only derived account returns and non-price fields to the repo.
    daily = d[["ret", "orders", "fills", "exposure"]].reset_index()
    tables["daily"].extend(daily.assign(rule=rule).to_dict("records"))
    if rule[0] != "D":
        stats_by_group(tables, rule, ledger, labels)
        if not ledger.trades.empty:
            cols = ["date", "symbol", "qty", "decision_min", "entry_sec", "exit_sec",
                    "outage", "gross_bp", "net_bp", "contribution"]
            tables["orders"].extend(ledger.trades[cols].assign(rule=rule).to_dict("records"))
    if not ledger.missed.empty:
        tables["missed"].extend(ledger.missed.assign(rule=rule).to_dict("records"))


def record(tables, ledgers, rule, stage, ledger):
    metrics = summarize(ledger)
    tables["periods"].append(dict(rule=rule, period=stage,
                                   first=ledger.daily.index.min(), last=ledger.daily.index.max(),
                                   **metrics))
    d = ledger.daily
    for year, sub in d.groupby(d.index.year):
        tables["years"].append(dict(rule=rule, period=stage, year=year, trades=sub.fills.sum(),
                                    active=sub.fills.gt(0).sum(), **performance(sub.ret)))
    for kind in ["daily", "trades", "missed"]:
        data = getattr(ledger, kind)
        if not data.empty:
            data.to_csv(ledgers / f"{rule}_{stage}_{kind}.csv", index=kind=="daily")
    return metrics["total_pct"]


def controls_a(tables, book, rule, orders, reference, ledger):
    start, end = SPLIT["A"][2]
    control = replay(book, reference, start, end)
    d, baseline = ledger.daily, control.daily
    scale = d.fills.sum()/baseline.fills.sum()
    diff = d.ret - baseline.ret*scale
    tables["control"].append(dict(rule=rule, control_trades=baseline.fills.sum(),
                                  scale=scale, control_total_pct=compounds(baseline.ret)*100,
                                  difference_day_bp=1e4*diff.mean(), **circular(diff)))
    post = replay(book, orders, "2024-05-13", end)
    tables["post_publication"].append(dict(rule=rule, **summarize(post)))
    b = book.bars["SPY"]
    vola = (np.max(b.high[:, :30], 1)-np.min(b.low[:, :30], 1))/b.open[:, 0]
    bins = pd.Series(np.where(~np.isfinite(vola), "unknown",
                              np.where(vola >= .01, "high", "normal")), index=book.cal.dates)
    for k, part in d.groupby(bins.reindex(d.index)):
        tables["regime"].append(dict(rule=rule, first30=k, days=len(part),
                                     trades=part.fills.sum(), total_pct=100*compounds(part.ret),
                                     mean_active_bp=part.loc[part.fills>0, "ret"].mean()*1e4))


def us(tables, ledgers, group, stages):
    end = SPLIT[group][len(stages)-1][1]
    if group == "B":
        book = screen_history(end)
        orders = signals.screens(book)
    else:
        cal, hist, _ = spy_history() if group == "A" else stock_history()
        cal = cal.before(end)
        book = MinuteBook(cal, {s: b.first(len(cal.dates)) for s, b in hist.items()})
        if group == "A":
            orders, controls = signals.spy(book)
        else:
            orders = signals.panel(book)
    for rule in sorted(orders):
        for stage, (start, end) in zip(stages, SPLIT[group][:len(stages)], strict=True):
            if rule == "A.F" and stage == "development":
                start = "2013-03-01"
            slots = 3 if group == "C" else 1
            base = replay(book, orders[rule], start, end, BASE, slots, detail=True)
            pct = record(tables, ledgers, rule, stage, base)
            if stage == "validation":
                validation = pct
            if stage == "holdout":
                variants = ALL + (EXTRA if group == "B" else [])
                runs = {sc.name: replay(book, orders[rule], start, end, sc, slots)
                        if sc != BASE else base for sc in variants}
                holdout_checks(tables, rule, base, runs, validation)
                if group == "A":
                    controls_a(tables, book, rule, orders[rule], controls[rule], base)
        print(rule, "complete", flush=True)


def international(tables, ledgers, stages):
    for name in world.MARKETS:
        prior = {}
        for stage, (start, end) in zip(stages, SPLIT["D"][:len(stages)], strict=True):
            frame = world.sample(name, start, end)
            tables["world_quality"].append(dict(period=stage, **frame[1]))
            for side in ("U", "D"):
                rule = f"D.{side}.{name}"
                base = world.simulate(name, side, frame)
                pct = record(tables, ledgers, rule, stage, base)
                if stage == "validation":
                    prior[side] = pct
                if stage == "holdout":
                    runs = {k: world.simulate(name, side, frame, k)
                            for k in ["frictionless", "stress", "outage_5pct", "price_only"]}
                    holdout_checks(tables, rule, base, {"base": base, **runs}, prior[side])


def screen(h):
    if len(h) != 34 or h.rule.nunique() != 34:
        raise ValueError("Incomplete registered family")
    h["holm_p"] = holm(h.p)
    gates = dict(in_scope=h.rule.str[0].isin(["A", "B"]), validation=h.validation_pct>0,
                 activity=h.active>=100, annual=h.cagr_pct>=3, sharpe=h.sharpe>=1,
                 family=h.holm_p<.05, cost=h.stress_pct>0, delay=h.late_pct>0,
                 top_days=h.ex_top5_pct>0, top_year=h.ex_best_year_pct>0,
                 exit_known=h.unresolved.eq(0))
    h["failed"] = [",".join(k for k, v in gates.items() if not v.iloc[i])
                   for i in range(len(h))]
    h["advance"] = h.failed.eq("")
    return h


def run(preview=False, us_only=False):
    stages = PERIODS[:2] if preview else PERIODS
    folder = CACHE / "preliminary" if preview else OUT
    ledgers = CACHE / ("training_ledgers" if preview else "ledgers")
    ledgers.mkdir(parents=True, exist_ok=True)
    folder.mkdir(parents=True, exist_ok=True)
    tables = defaultdict(list)
    for group in "ABC":
        us(tables, ledgers, group, stages)
    if not us_only:
        international(tables, ledgers, stages)
    for key, rows in tables.items():
        frame = pd.DataFrame(rows)
        if key == "holdout" and not us_only:
            frame = screen(frame)
        if key == "daily":
            frame = frame[["rule", "date", "ret", "orders", "fills", "exposure"]]
        frame.to_csv(folder / f"{key}.csv", index=False,
                     float_format="%.12g" if key in ["orders", "daily"] else "%.8g",
                     date_format="%Y-%m-%d")
    print("summaries", folder, "local raw-price ledgers", ledgers)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--preliminary", action="store_true")
    cli.add_argument("--verified", action="store_true",
                     help="skip rehash after a successful sources.py check")
    args = cli.parse_args()
    if not args.verified:
        verify(True, ["spy", "screens", "panel", "world"])
    run(args.preliminary)
