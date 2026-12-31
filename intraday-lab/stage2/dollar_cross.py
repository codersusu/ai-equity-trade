"""Does the low-turnover sleeve depend on the intraday volume vendor?

The ex ante rankings and the set with observable primary liquidity are
fixed. Daily closing dollar volume is an intentionally different proxy.
It has selection bias of its own. None of these diagnostics can advance.
"""
import argparse
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

import daily_check
from ledger import CAL, WINDOWS, Plan, Observation, PrintPair
from news_pools import NAMES, KEYS, PRINTS, settle_book
import resolution
from scoring import OUT, publish
import stock_rules

SOURCES = ("minute", "daily")
POOLS = {"original": "regular", "thin": "low"}
CASES = ("base", "stress", "stress_late", "partial")
LEVEL = 20_000_000.


def read(path):
    return pd.read_csv(path, keep_default_na=False, low_memory=False, float_precision="round_trip")


def candidate_rows(root):
    t = read(root/"test/capacity_candidates.csv.gz")
    t = t[t.window.isin(["develop", "validate", "test"])].copy()
    t["date"] = pd.to_datetime(t.date)
    t["i"] = CAL.dates.get_indexer(t.date)
    assert t.i.gt(0).all() and CAL.full[t.i].all()
    assert not t.duplicated(KEYS+["rule"]).any()
    assert not t.duplicated(["rule", "date", "position"]).any()
    assert t.groupby(KEYS).band.nunique().eq(1).all()
    return t.sort_values(["date", "rule", "position"]).reset_index(drop=True)


def classify(values):
    count = values.shape[0]
    totals = values.notna().sum(axis=1)
    medians = values.median(axis=1, skipna=True)
    label = np.select([totals.lt(16), medians.ge(LEVEL)], ["unknown", "regular"], default="low")
    assert len(label) == count
    return totals.to_numpy(), label


def measure(book, raw, other, full):
    """Match the t-20 through t-1 full sessions, never today's record."""
    q = book[["date", "symbol", "i", "band"]].drop_duplicates().reset_index(drop=True)
    assert not q.duplicated(KEYS).any()
    i = np.searchsorted(full, q.i)
    assert i.min() >= 20 and (full[i] == q.i).all()
    prior = full[i[:, None]-np.arange(20, 0, -1)[None, :]]
    assert (prior[:, -1] < q.i).all()
    codes = np.repeat(q.symbol.to_numpy(), 20)
    grid = pd.MultiIndex.from_arrays([prior.ravel(), codes], names=["i", "symbol"])
    def previous(x, field):
        obs = x.set_index(["i", "symbol"], verify_integrity=True)[field]
        matrix = obs.astype(float).reindex(grid).to_numpy().reshape(len(q), 20)
        return pd.DataFrame(matrix)
    a, b = previous(raw, "dollars"), previous(other, "dollar")
    q["minute_count"], old = classify(a)
    assert q.band.eq(old).all()
    q["daily_count"], q["daily_band"] = classify(b)
    q["shared"], q["same_minute"] = classify(a.where(b.notna()))
    n, q["same_daily"] = classify(b.where(a.notna()))
    assert q.shared.eq(n).all()
    q["replacement"] = q.daily_band.where(q.band.ne("unknown") & q.daily_band.ne("unknown"), q.band)
    assert q.replacement.eq("unknown").equals(q.band.eq("unknown"))
    return q


def data(root):
    daily_check.prepare()
    t = candidate_rows(root)
    rows, quotes = [], []
    full = np.flatnonzero(CAL.full)
    for m, g in t.groupby(t.date.dt.strftime("%Y-%m"), sort=True):
        history, days, now = stock_rules.history(m)
        extras = daily_check.window(days)
        q = measure(g, history, extras, full)
        rows.append(q)
        seen = q[q.band.ne("unknown")][["i", "symbol"]]
        base = stock_rules.records(m, "opening")
        fields = ["i", "symbol", "c14", "cap15", *PRINTS]
        chosen = seen.merge(base[fields], on=["i", "symbol"], how="inner", validate="1:1")
        assert len(chosen) == len(seen) and chosen.c14.ge(10).all() and chosen.cap15.ge(1).all()
        quotes.append(chosen)
        if m.endswith("-12"):
            print("Checked liquidity inputs through", m, flush=True)
    labels = pd.concat(rows, ignore_index=True)
    marks = pd.concat(quotes, ignore_index=True).set_index(["i", "symbol"], verify_integrity=True)
    ranked = t.merge(labels, on=[*KEYS, "i", "band"], how="left", validate="m:1")
    assert ranked.replacement.notna().all()
    return labels.drop(columns="i"), ranked, marks


def plans(rows, rule, pool, source):
    label = {"minute": "band", "daily": "replacement"}[source]
    allow = rows[label].eq(POOLS[pool]) & rows.rule.eq(rule)
    z = rows.loc[allow].sort_values(["date", "position"])
    return z.groupby("date", sort=False).head(3).copy()


def prices(picked, marks):
    t = picked.join(marks, on=["i", "symbol"], validate="1:1")
    assert t.c14.notna().all()
    fixed = []
    for r in t.itertuples():
        p = Plan(r.i, r.symbol, 15, 16, 385, r.c14, int(r.cap15), -r.position)
        early = PrintPair(r.o16, r.v16, r.x385, r.v385, r.t385)
        late = PrintPair(r.o20, r.v20, r.x387, r.v387, r.t387)
        fixed.append(Observation(p, early, late))
    return fixed


def path_reference(root):
    table = read(root/"test/rerank_daily.csv.gz")
    output = {}
    for w in ["develop", "validate", "test"]:
        main = read(root/("test" if w == "test" else "validate")/w/"daily.csv.gz").set_index("date")
        thin = table[table.window.eq(w)].set_index("date")
        pd.testing.assert_index_equal(main.index, thin.index)
        output[w] = main.join(thin.drop(columns="window"), validate="1:1")
        output[w].index = pd.to_datetime(output[w].index)
    return output


def evaluate(t, marks, root):
    calendars = path_reference(root)
    summaries, orders, daily = [], [], {w: {} for w in calendars}
    for source in SOURCES:
        for w, ref in calendars.items():
            first, last = WINDOWS[w]
            days = CAL.dates[(CAL.dates >= first) & (CAL.dates <= last)]
            assert days.equals(ref.index)
            cash = settle_book(CAL, w)
            obs = t[t.window.eq(w)]
            for rule, pool in product(NAMES, POOLS):
                picked = plans(obs, rule, pool, source)
                old = plans(obs, rule, pool, "minute")
                shared = int(picked.index.isin(old.index).sum())
                key = dict(window=w, rule=rule, pool=pool, source=source)
                fixed = prices(picked, marks)
                for case in CASES:
                    r, ledger = resolution.account(fixed, rule, case, days, cash)
                    if source == "minute":
                        name = rule if pool == "original" else rule+"/thin"
                        np.testing.assert_allclose(r, ref[name+"/"+case].astype(float), rtol=0., atol=1e-14)
                    daily[w][f"{rule}/{pool}/{source}/{case}"] = r
                    if not len(ledger):
                        ledger = ledger.assign(date=pd.Series(dtype="datetime64[ns]"))
                    log = ledger.merge(picked[KEYS+["position", "daily_band", "band"]],
                                       on=KEYS, how="left", validate="1:1")
                    assert log.position.notna().all()
                    active = log[log.qty.gt(0)]
                    assert abs(((1+r).prod()-1)*30000-active.pnl.sum()) < 1e-6
                    summaries.append(dict(**key, scenario=case, signals=len(log), common=shared,
                        trades=len(active), active=active.date.nunique(), missed=len(log)-len(active),
                        unresolved=active.outage.sum(), net_usd=active.pnl.sum(), total_pct=((1+r).prod()-1)*100,
                        ex_five_pct=((1+r.drop(r.nlargest(5).index)).prod()-1)*100))
                    if case == "base" and len(log):
                        orders.append(log.assign(**key))
            print("Checked", source, w, len(NAMES)*len(POOLS)*len(CASES), "paths", flush=True)
    logs = pd.concat(orders, ignore_index=True)
    paths = pd.concat([pd.DataFrame(q).rename_axis("date").reset_index().assign(window=w)
                       for w, q in daily.items()], ignore_index=True)
    return pd.DataFrame(summaries), logs, paths


def attribution(logs):
    t = logs[logs.source.eq("minute") & logs.qty.gt(0)].copy()
    t["evidence"] = np.select([t.daily_band.eq("unknown"), t.band.eq(t.daily_band)],
                               ["unavailable", "same"], default="changed")
    keys = ["window", "rule", "pool", "evidence"]
    grid = pd.MultiIndex.from_product([["develop", "validate", "test"], NAMES, POOLS,
                  ["same", "changed", "unavailable"]], names=keys)
    return t.groupby(keys).agg(trades=("qty", "size"), shares=("qty", "sum"),
                               net_usd=("pnl", "sum")).reindex(grid, fill_value=0).reset_index()


def run(root=OUT):
    labels, ranked, marks = data(root)
    summary, orders, paths = evaluate(ranked, marks, root)
    shares = attribution(orders)
    maps = ranked.groupby(["window", "rule", "band", "daily_band", "same_minute", "same_daily"]
                          ).size().rename("candidates").reset_index()
    for name, frame in {"labels.csv.gz": labels, "matrix.csv": maps, "summary.csv": summary,
                        "orders.csv.gz": orders, "daily.csv.gz": paths, "shares.csv": shares}.items():
        publish(frame, root/"test"/("dollar_"+name), precision="%.16g")
    print("Verified original liquidity bands for", len(labels), "security-days")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
