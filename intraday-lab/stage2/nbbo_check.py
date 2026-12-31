"""Public sample only: direct spread, displayed size and clock sensitivity.

Two adjacent dates are not a calibration set. Benchmark the *same* clocks
on every asset-day in each group, regardless of signals. No new returns.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from inputs import HOME, PARENT
from issuers import sp_members
from ledger import TIER
from nbbo_io import CLOCKS, CUTS, DAYS, DELAYS, FOLDER
from pools import EQUITY, GROUPS
from scoring import OUT, publish
from stock_rules import STOCKS
from taq_io import convert

CLOCK = {"B": (1031, 1556), "M": (935, 1555), "X": (946, 1555)}
NANO = 10**9
INDEX = ["day", "symbol"]


def groups(root):
    for category, names in GROUPS.items():
        if category != "reference":
            yield "B", category, "single", names, 27000.
            yield "M", category, "single", names, 27000.
            yield "M", category, "group", names, 27000./len(names)
    registry = pd.read_csv(HOME/"rolling_funds.csv.gz", keep_default_na=False)
    valid = registry.month.eq("2026-03") & registry.decision.eq("eligible")
    extra = sorted(set(registry.loc[valid, "symbol"])-set(EQUITY))
    yield "B", "march_extra", "single", extra, 27000.
    yield "M", "march_extra", "third", extra, 9000.
    yield "M", "march_extra", "group", extra, 3000.
    old = pd.read_csv(PARENT/"stocks.csv", keep_default_na=False).symbol.to_list()
    yield "X", "fixed65", "third", old, 9000.
    index = sp_members().loc["2026-03-31"]
    yield "X", "march_index", "third", index.index[index].to_list(), 9000.
    t = pd.read_csv(root/"test/test/trades.csv.gz", keep_default_na=False, dtype=str,
                    usecols=["rule", "date", "symbol"])
    assert t.date.max() <= "2026-03-31"
    t = t.loc[t.date.ge("2025-04-01")]
    for rule in STOCKS:
        if rule.startswith(("X.", "N.")):
            names = sorted(t.loc[t.rule.eq(rule), "symbol"].unique())
            yield "X", rule, "third", names, 9000.


def elapsed(a):
    s, ns = np.divmod(a, NANO)
    h, ms = np.divmod(s, 10000)
    m, s = np.divmod(ms, 100)
    return ((h*60+m)*60+s)*NANO+ns


def screen(table):
    t = table
    bid, ask = t.bid, t.ask
    seen = t.stamp.notna() & t.test.eq("N") & t.lot.gt(0)
    positive = bid.gt(0) & ask.gt(0) & t.bs.gt(0) & t.az.gt(0)
    def regular(c):
        return c.isin(["R", "O"]) | (t.tape.eq("C") & c.isin(["Y", "F"]))
    firm = regular(t.bc) & regular(t.ac) & t.band.isin(["", "A"]) & t.status.eq("")
    labels = np.select([~seen, ~positive, bid.eq(ask), bid.gt(ask), ~firm],
                     ["absent", "one_sided", "locked", "crossed", "condition"], default="usable")
    result = t[INDEX+["slot", "lot", "stamp", "bid", "ask", "bs", "az"]].copy()
    result["reason"] = labels
    result["mid"] = ((bid+ask)/2).where(labels == "usable")
    stamp = t.stamp.fillna(0).to_numpy(dtype=np.int64)
    age = elapsed(CUTS[t.slot])-elapsed(stamp)
    assert (age > 0).all()
    result["age_sec"] = np.where(t.stamp.notna(), age/NANO, np.nan)
    return result


def build_grid(raw, names, day):
    # A bin k stores the last change strictly before cut k and no earlier
    # than cut k-1. Carry state, never skip a non-executable last message.
    idx = pd.MultiIndex.from_product([names, range(len(CUTS))], names=["symbol", "slot"])
    need = idx.to_frame(index=False).sort_values("slot")
    prior = raw[raw.symbol.isin(names)].sort_values("slot")
    quotes = pd.merge_asof(need, prior, on="slot", by="symbol", direction="backward")
    quotes["day"] = day
    return screen(quotes)


def pair(grid, which, names, base, delay, dollars, limit, *, planned=None):
    left, right = CLOCK[which]
    sub = grid[grid.symbol.isin(names)]
    def snap(clock, after):
        code = CLOCKS.index(clock)*len(DELAYS)+DELAYS.index(after)
        return sub.loc[sub.slot.eq(code)].set_index(INDEX).sort_index()
    entry, leave = snap(left, 0), snap(right, 0)
    buy, sell = snap(left, delay), snap(right, delay)
    assert entry.index.equals(buy.index) and entry.index.equals(sell.index)
    linked = entry.mid.notna() & leave.mid.notna() & buy.mid.notna() & sell.mid.notna()
    if planned is None:
        amount = np.floor(dollars/entry.mid)
    else:
        if not planned.index.is_unique or not planned.index.equals(entry.index):
            raise ValueError("Missing or repeated order")
        amount = planned
    good = linked & amount.ge(1)
    result = pd.DataFrame(index=entry.index)
    result["eligible"] = linked
    result["shares"] = amount.where(good)
    result["buy_ok"] = good & buy.az.ge(amount)
    result["sell_ok"] = good & sell.bs.ge(amount)
    result["both_ok"] = result.buy_ok & result.sell_ok
    result["small"] = good & amount.lt(buy.lot)
    result["irregular"] = good & amount.mod(buy.lot).ne(0)
    result["buy_bp"] = (1e4*(buy.ask/entry.mid-1)).where(good)
    result["sell_bp"] = (1e4*(1-sell.bid/leave.mid)).where(good)
    result["total_bp"] = result.buy_bp+result.sell_bp
    result["above_base"] = good & result.total_bp.gt(base)
    result["above_stress"] = good & result.total_bp.gt(limit)
    result["buy_age_s"] = buy.age_sec.where(good)
    result["sell_age_s"] = sell.age_sec.where(good)
    result["age_s"] = result[["buy_age_s", "sell_age_s"]].max(axis=1)
    result["age_60"] = good & result.age_s.gt(60.)
    return result.reset_index()


def summary(z):
    use = z.shares.notna()
    valid = z[use]
    fields = ["eligible", "buy_ok", "sell_ok", "both_ok", "small", "irregular",
              "above_base", "above_stress", "age_60"]
    totals = {k: int(z[k].sum()) for k in fields}
    for k in ["shares", "buy_bp", "sell_bp", "total_bp", "age_s"]:
        for suffix, q in [("p50", .5), ("p90", .9)]:
            totals[f"{k}_{suffix}"] = valid[k].quantile(q)
    return dict(pairs=len(z), sized=int(use.sum()), **totals)


def evaluate(grid, data):
    qc, costs = [], []
    for method, code, allocation, names, dollars in data:
        level = "stock" if method == "X" or code == "march_extra" else code
        friction = TIER[level]
        base = 2*sum(friction[:2])
        limit = 2*sum(friction[2:])
        meta = dict(clock=method, cohort=code, allocation=allocation,
                    symbols=len(names), dollars=dollars, baseline_bp=base, stress_bp=limit)
        assert len(set(names)) == len(names)
        for seconds in DELAYS:
            sample = pair(grid, method, names, base, seconds, dollars, limit)
            for day in list(DAYS)+["both"]:
                part = sample if day == "both" else sample[sample.day.eq(day)]
                costs.append({**meta, "when": day, "seconds": seconds, **summary(part)})
        if allocation == "group":
            continue
        for clock in CLOCK[method]:
            code_index = CLOCKS.index(clock)
            sub = grid[grid.symbol.isin(names) & (grid.slot//len(DELAYS)).eq(code_index)]
            for label in ["absent", "one_sided", "locked", "crossed", "condition", "usable"]:
                chosen = sub[sub.reason.eq(label)]
                qc.append(dict(clock=method, cohort=code, hhmm=clock, snapshots=len(sub),
                               status=label, count=len(chosen)))
    return pd.DataFrame(costs), pd.DataFrame(qc)


def run(root=OUT):
    definitions = list(groups(root))
    names = sorted({s for _, _, _, codes, _ in definitions for s in codes})
    source = []
    for day in DAYS:
        table = convert(day, pd.read_parquet(FOLDER/f"{day}.parquet"))
        source.append(build_grid(table, names, day))
    grid = pd.concat(source, ignore_index=True)
    assert len(grid) == len(DAYS)*len(CUTS)*len(names)
    costs, qc = evaluate(grid, definitions)
    publish(costs, root/"test/nbbo_costs.csv")
    publish(qc, root/"test/nbbo_states.csv")
    print(len(names), "unique tickers,", len(grid), "snapshots", grid.reason.value_counts().to_dict())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
