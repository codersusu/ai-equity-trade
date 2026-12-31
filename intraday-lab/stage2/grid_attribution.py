"""Reconcile both historical candidate lists before attributing any order difference.

The population is the union of published pre-ranking candidates per rule,
not all US stocks. Identity, membership and disclosure are held fixed. No
new trades are simulated and no realized return is used to classify a move.
"""
import argparse
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from ledger import CAL
from resolution import OPTIONS, io, primary, read_month
from scoring import OUT, publish

ITEM = ["date", "symbol", "rule"]
PAIR = ["date", "symbol"]
REASONS = ("common", "rank", "daily_history", "band", "opening_history", "opening", "relative", "direction")
PATHS = ["rule", "pool", "signal", "execution"]


def read_test(root, name):
    frame = pd.read_csv(root/"test"/f"resolution_{name}.csv.gz", keep_default_na=False, parse_dates=["date"])
    return frame[frame.window.eq("test")].copy()


@lru_cache(maxsize=3)
def history(m):
    """Align the same observed days. Missing bars are never imputed."""
    one = primary.day_records(m).set_index(["symbol", "i"])
    five = read_month(m, "history").set_index(["symbol", "i"])
    assert one.index.is_unique and five.index.is_unique and len(one) == len(five)
    five = five.reindex(one.index)
    # The five-minute reducer already checked the minute counts before
    # removing the duplicate column. Confirm the remaining bounds too.
    assert one.minutes.between(five.bars, 5*five.bars).all()
    d = pd.DataFrame(index=one.index)
    for k, table, count, minimum in [(1, one, "minutes", 300), (5, five, "bars", 60)]:
        d[f"d{k}"] = table.dollars.where(table[count].ge(minimum))
        d[f"v{k}"] = table.dv15
        d[f"c{k}"] = table.close
    return d


def previous(values):
    count = np.isfinite(values).sum(axis=1)
    enough = count >= 16
    med = np.full(len(values), np.nan)
    if enough.any():
        med[enough] = np.nanmedian(values[enough], axis=1)
    return med, count


def reasons(block, m):
    """Rebuild the support and observable predicates on just the union of candidates."""
    place = io.MONTHS.index(m)
    data = pd.concat([history(x) for x in io.MONTHS[max(place-2, 0):place+1]])
    x = block[ITEM+["member", "cik"]].reset_index(drop=True).copy()
    i = CAL.dates.get_indexer(x.date)
    days = np.flatnonzero(CAL.full)
    ix = np.searchsorted(days, i)
    assert np.array_equal(days[ix], i) and ix.min() >= 20
    # Previous 20 complete sessions and today's opening only.
    indices = days[ix[:, None]+np.arange(-20, 1)]
    keys = pd.MultiIndex.from_arrays([np.repeat(x.symbol.to_numpy(), 21), indices.ravel()])
    panel = data.reindex(keys)
    today = pd.MultiIndex.from_arrays([x.symbol, i])
    idx = ["symbol", "i"]
    clocks = {1: primary.records(m, "opening").set_index(idx), 5: read_month(m, "orders").set_index(idx)}
    for k in (1, 5):
        suffix = str(k)
        morning = clocks[k][primary.EARLY].reindex(today).reset_index(drop=True)
        amount = panel["d"+suffix].to_numpy().reshape(len(x), 21)
        dollar, n_day = previous(amount[:, :-1])
        opening = panel["v"+suffix].to_numpy().reshape(len(x), 21)
        normal, n_open = previous(opening[:, :-1])
        last = panel["c"+suffix].to_numpy().reshape(len(x), 21)[:, -2]
        prev = np.where(CAL.full[i-1], last, np.nan)
        now = opening[:, -1]
        x["days"+suffix] = n_day
        x["starts"+suffix] = n_open
        x["band"+suffix] = np.select([dollar >= 20e6, n_day >= 16], ["regular", "low"], default="unknown")
        room = morning.cap15.ge(np.floor(9000./morning.c14)) & morning.c14.le(9000.)
        x["room"+suffix] = room
        x["ready"+suffix] = np.isfinite(now)
        ok = morning.c14.ge(10.) & morning.cap15.ge(1.) & (now >= 500_000.)
        x["opening"+suffix] = ok
        rv = now/normal
        x["relative"+suffix] = (rv >= 2.)
        gap = morning.o0/prev-1
        up = morning.c14.gt(morning.o0)
        breakout = morning.c4.gt(morning.o0) & morning.c14.gt(morning.h5)
        direction = np.select([x.rule.eq("N.up"), x.rule.eq("N.down")],
                              [up & gap.between(.02, .20), up & gap.between(-.20, -.02)],
                              default=breakout)
        x["direction"+suffix] = ok & direction
        x["rv"+suffix] = rv
    return x


def evidence(ref):
    assert not ref.duplicated(ITEM+["signal"]).any()
    universe = ref[ITEM+["member", "cik"]].drop_duplicates()
    assert not universe.duplicated(ITEM).any()
    cells = []
    for m, g in universe.groupby(universe.date.dt.strftime("%Y-%m")):
        cells.append(reasons(g, m))
        if m.endswith("-12"):
            print("Reconstructed support through", m, flush=True)
    table = pd.concat(cells, ignore_index=True)
    for side in (1, 5):
        suffix = str(side)
        eligible = (table["days"+suffix].ge(16) & table["relative"+suffix] & table["direction"+suffix])
        ranked = table[eligible].sort_values(["date", "rule", "rv"+suffix, "symbol"],
                                             ascending=[True, True, False, True])
        rank = ranked.groupby(["date", "rule"], sort=False).cumcount()+1
        table["rank"+suffix] = rank.reindex(table.index, fill_value=0)
        sample = table.loc[eligible, ITEM+[s+suffix for s in ("band", "rank", "room")]].copy()
        other = ref[ref.signal.eq(side)][ITEM+["band", "position", "room"]]
        sample.columns = other.columns
        pd.testing.assert_frame_equal(sample.set_index(ITEM).sort_index(), other.set_index(ITEM).sort_index())
        print(side, "minute candidates", len(sample), "all ranks, capacity and bands matched", flush=True)
    return table.drop(columns=["rv1", "rv5"]).sort_values(ITEM).reset_index(drop=True)


def inside(cells, suffix, pool):
    band = cells["band"+suffix]
    regular = band.eq("regular")
    return {"original": regular, "member": regular & cells.member, "outside": regular & ~cells.member,
            "thin": band.eq("low"), "union": band.ne("unknown")}[pool]


def top(cells, suffix, pool):
    rank = cells["rank"+suffix]
    q = cells[inside(cells, suffix, pool) & rank.gt(0)].sort_values("rank"+suffix)
    return q.groupby(["date", "rule"]).head(3).index


def classify(cells, source, pool):
    """Report overlapping failures too; priority only applies to the single accounting label."""
    a, b = str(source), str(6-source)
    x = cells.loc[top(cells, a, pool)].copy()
    common = x.index.isin(top(cells, b, pool))
    in_band = inside(x, b, pool)
    known = x["days"+b].ge(16)
    baseline = x["starts"+b].ge(16)
    opening = x["opening"+b]
    rv = x["relative"+b]
    out = x[ITEM].copy()
    out["common"] = common
    out["rank"] = in_band & x["rank"+b].gt(0) & ~common
    out["daily_history"] = ~known
    out["band"] = known & ~in_band
    out["opening_history"] = ~baseline
    out["opening"] = ~opening
    out["relative"] = baseline & x["ready"+b] & ~rv
    out["direction"] = opening & ~x["direction"+b]
    out["reason_grid"] = np.select([out[k] for k in REASONS], REASONS, default="unexplained")
    assert not out.reason_grid.eq("unexplained").any()
    assert not (out.common & out[list(REASONS[1:])].any(axis=1)).any()
    return out.assign(pool=pool, signal=source)


def summarize(cells, orders):
    identity = ITEM+["pool", "signal"]
    flags = pd.concat([classify(cells, k, p) for p in OPTIONS for k in (1, 5)], ignore_index=True)
    assert not flags.duplicated(identity).any()
    joined = orders.merge(flags, on=identity, how="outer", validate="m:1", indicator=True)
    assert joined._merge.eq("both").all() and not joined.duplicated(identity+["execution"]).any()
    assert len(joined) == 2*len(flags)
    joined["filled"] = joined.qty.gt(0)
    by = joined.groupby(PATHS+["reason_grid"], sort=True)
    detail = by.agg(plans=("symbol", "size"), trades=("filled", "sum"), unresolved=("outage", "sum"),
                    net_usd=("pnl", "sum")).reset_index()
    all_keys = pd.MultiIndex.from_product([sorted(cells.rule.unique()), OPTIONS, [1, 5], [1, 5], REASONS],
                                          names=PATHS+["reason_grid"])
    detail = detail.set_index(all_keys.names).reindex(all_keys, fill_value=0).reset_index()
    subset = flags.groupby(["rule", "pool", "signal"])
    overlap = subset[list(REASONS)].sum()
    overlap.insert(0, "plans", subset.size())
    overlap = overlap.reindex(all_keys.droplevel(["execution", "reason_grid"]).unique(), fill_value=0)
    return detail, overlap.reset_index()


def run(root=OUT):
    ref = read_test(root, "candidates")
    cells = evidence(ref)
    detail, overlap = summarize(cells, read_test(root, "orders"))
    for name, df in (("evidence.csv.gz", cells), ("attribution.csv", detail), ("failures.csv", overlap)):
        publish(df, root/"test"/("grid_"+name), precision="%.16g")
    print("All", len(cells), "records and", detail.plans.sum(), "plan rows classified")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
