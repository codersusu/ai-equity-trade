"""One-at-a-time fragility of the two earnings-gap rules. PLAN section 17.

No ranking of parameter sets. Every centre and neighbour is published. Only
derived signal features for the small envelope around the original rules
are reported. Held-out returns were known when the ranges were fixed.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import later
import news_pools as pools
import summer
from release_check import headers
from scoring import OUT, publish

RULES = ("N.up", "N.down")
CASES = ("base", "stress", "stress_late")
LIMITS = {
    # Min and max absolute gap, min relative volume, strict opening drift.
    "original": (.02, .20, 2., 0.),
    "lo1": (.01, .20, 2., 0.), "lo3": (.03, .20, 2., 0.),
    "hi15": (.02, .15, 2., 0.), "hi25": (.02, .25, 2., 0.),
    "vol1.5": (.02, .20, 1.5, 0.), "vol2.5": (.02, .20, 2.5, 0.),
    "drift-25": (.02, .20, 2., -.0025), "drift25": (.02, .20, 2., .0025)}
KEYS = ["date", "symbol"]
FEATURES = "date symbol rule accession gap rv early".split()
FILL = "date symbol qty outage gross pnl".split()
COSTS = "commission regulatory spread slip outage_cost".split()


def envelope(info, days):
    """Start with issuer, turnover, price, opening liquidity and news fixed."""
    keep = (info.sec & info.accession.notna() & info.rv.ge(1.5)
            & info.early.gt(-.0025) & info.gap.abs().between(.01, .25))
    sample = info.loc[keep].copy()
    sample["rule"] = np.where(sample.gap.gt(0), "N.up", "N.down")
    sample["date"] = days[sample.i]
    sample["event"] = sample.accession
    assert not sample.duplicated(KEYS).any()
    assert np.isfinite(sample[["gap", "early", "rv"]]).all().all()
    return sample


def pick(sample, change):
    lo, hi, volume, drift = LIMITS[change]
    # The ranking function deliberately receives no prices beyond 09:44.
    x = sample[FEATURES]
    mask = x.gap.abs().between(lo, hi) & x.rv.ge(volume) & x.early.gt(drift)
    ordered = x.loc[mask].sort_values(["date", "rv", "symbol"], ascending=[True, False, True])
    return ordered.groupby("date", sort=False).head(3).index


def sample_month(cal, grid, marks, gate):
    """Keep these controls separate from the ranks and their price evidence."""
    g = grid.loc[grid.rich].copy()
    g["sec"] = g.rich & g.liquidity.ge(20e6) & g.cik.gt(0) & g.sic.gt(0)
    g["early"] = g.c14/g.o0-1
    e = gate(g, cal.dates)
    return e, marks.loc[e.index]


def periods(old, cal, samples):
    data, execution = zip(*samples, strict=True)
    tape = pd.concat(data, ignore_index=True)
    prices = pd.concat(execution, ignore_index=True)
    assert tape.index.equals(prices.index)
    assert not tape.duplicated(KEYS).any()
    for window, (start, end) in pools.SEGMENTS.items():
        if old != (window == "earlier"):
            continue
        days = cal.dates[(cal.dates >= start) & (cal.dates <= end)]
        orders = tape[tape.date.between(start, end)]
        cash = pools.settle_book(cal, window)
        yield window, days, orders, prices, cash


def long_history(old, gate=envelope):
    samples = []
    for cal, month, grid, marks in pools.grids(old):
        samples.append(sample_month(cal, grid, marks, gate))
        if month.endswith("-12"):
            print("Morning controls through", month, flush=True)
    yield from periods(old, cal, samples)


def short_history(gate=envelope):
    news = headers()
    for window in ("summer", "later"):
        data, execution = [], []
        for v in (list(summer.USE) if window == "summer" else [89]):
            if window == "summer":
                cal, active = summer.window(v)
                active = active[(cal.dates[active] >= summer.USE[v][0]) & (cal.dates[active] <= summer.USE[v][1])]
                source = summer.src.FOLDER/f"{v}.parquet"
                ids = [("2026q1", active)]
            else:
                cal, active = later.CAL, later.STAGE
                source = later.DEST/"intraday.parquet"
                first = cal.dates[active] < later.SWITCH
                ids = [("2026q2", active[first]), ("2026q3", active[~first])]
            raw = pd.read_parquet(source)
            f = later.features(raw, cal, active)
            messages = later.overnight(news, cal, active[0])
            prices = raw.rename(columns={"day": "i"})[summer.MARKS].set_index(["i", "symbol"])
            for quarter, block in ids:
                grid, _ = later.identities(block, quarter, messages, f, cal)
                e = gate(grid, cal.dates)
                data.append(e)
                execution.append(prices.loc[pd.MultiIndex.from_frame(e[["i", "symbol"]])].reset_index(drop=True))
        days = summer.CLOCK.dates if window == "summer" else later.DAYS[later.OBS]
        tape = pd.concat(data, ignore_index=True)
        quotes = pd.concat(execution, ignore_index=True)
        assert tape.index.equals(quotes.index)
        assert not tape.duplicated(KEYS).any()
        yield window, days, tape, quotes, None


def account(fixed, rule, case, days, cash):
    if cash is not None:
        book = cash(fixed, case)
        return book.daily.ret, book.trades, book.missed
    _, ledger, fills, misses = later.execute(fixed, rule, case, days)
    return (pd.DataFrame(ledger).set_index("date").ret,
            pd.DataFrame(fills), pd.DataFrame(misses, columns=[*KEYS, "reason"]))


def orders_frame(fills, skips):
    placed = fills[FILL].copy()
    placed["costs"] = fills[COSTS].sum(axis=1)
    placed["reason"] = "filled"
    if len(skips):
        missed = skips[KEYS+["reason"]].assign(qty=0, outage=0, gross=0., costs=0., pnl=0.)
        placed = pd.concat([placed, missed], ignore_index=True)
    assert not placed.duplicated(KEYS).any()
    return placed.sort_values(KEYS).reset_index(drop=True)


def controls(root, w):
    if w in pools.SEGMENTS:
        day, fill, miss = pools.originals(root, w)
        return day, fill, miss
    path = root/"test"
    daily = pd.read_csv(path/f"{w}_daily.csv.gz", parse_dates=["date"], float_precision="round_trip")
    day = daily.pivot(index="date", columns=["rule", "scenario"], values="ret")
    day.columns = [f"{r}/{c}" for r, c in day.columns]
    fill = pd.read_csv(path/f"{w}_trades.csv.gz", keep_default_na=False)
    miss = pd.read_csv(path/f"{w}_missed.csv", keep_default_na=False)
    return day, fill[fill.scenario == "base"], miss[miss.scenario == "base"]


def evaluate(root, inputs):
    results, logs, universe, daily = [], [], [], []
    for w, days, data, prices, cash in inputs:
        original, filled, skipped = controls(root, w)
        assert original.index.equals(days)
        universe.append(data[FEATURES].assign(window=w))
        paths = {}
        for rule in RULES:
            pool = data[data.rule == rule]
            first = pick(pool, "original")
            for label in LIMITS:
                orders = pick(pool, label)
                planned = pool.loc[orders]
                if cash is None:
                    fixed = planned.join(prices, validate="1:1")
                else:
                    fixed = list(pools.attach(planned, prices, rule))
                for case in CASES:
                    r, fills, misses = account(fixed, rule, case, days, cash)
                    assert r.index.equals(days)
                    assert len(fills)+len(misses) == len(orders)
                    log = orders_frame(fills, misses)
                    if label == "original":
                        np.testing.assert_allclose(r, original[f"{rule}/{case}"], atol=1e-14, rtol=0.)
                        if case == "base":
                            for t, ref, fields in [(fills, filled, KEYS+["event", "qty"]),
                                                   (misses, skipped, KEYS+["reason"])]:
                                a = t[fields].copy()
                                if len(a):
                                    a["date"] = a.date.dt.strftime("%Y-%m-%d")
                                b = ref.loc[ref.rule.eq(rule), fields]
                                assert a.to_numpy().tolist() == b.to_numpy().tolist(), (w, rule, fields)
                    key = dict(window=w, rule=rule, change=label, scenario=case)
                    paths[f"{rule}/{label}/{case}"] = r
                    equity = np.cumprod(np.r_[1., 1+r.to_numpy()])
                    amount = log.pnl.sum()
                    np.testing.assert_allclose((equity[-1]-1)*30000, amount, atol=1e-6, rtol=1e-12)
                    results.append(dict(**key, days=len(r), signals=len(orders), common=orders.isin(first).sum(),
                        removed=(~first.isin(orders)).sum(), added=(~orders.isin(first)).sum(),
                        trades=len(fills), active=fills.date.nunique(), missed=len(misses),
                        unresolved=log.outage.sum(), gross_usd=log.gross.sum(), costs_usd=log.costs.sum(),
                        net_usd=amount, total_pct=(equity[-1]-1)*100,
                        max_dd_pct=(equity/np.maximum.accumulate(equity)-1).min()*100,
                        ex_five_pct=((1+r.drop(r.nlargest(5).index)).prod()-1)*100))
                    logs.append(log.assign(**key))
        daily.append(pd.DataFrame(paths).reset_index(names="date").assign(window=w))
        print("Checked controls", w, "and scored", len(paths), "paths", flush=True)
    return results, logs, universe, daily


def run(root=OUT, streams=None):
    if streams is None:
        streams = (long_history(True), long_history(False), short_history())
    bundle = [evaluate(root, gen) for gen in streams]
    results, logs, universe, daily = [sum(parts, []) for parts in zip(*bundle, strict=True)]
    out = root/"test"
    publish(pd.DataFrame(results), out/"edges_summary.csv", precision="%.14g")
    publish(pd.concat(logs, ignore_index=True), out/"edges_orders.csv.gz", precision="%.13g")
    publish(pd.concat(universe, ignore_index=True), out/"edges_candidates.csv.gz", precision="%.17g")
    publish(pd.concat(daily, ignore_index=True), out/"edges_daily.csv.gz", precision="%.16g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, dest="root", default=OUT)
    run(**vars(cli.parse_args()))
