"""PLAN §43. Attribute same-day choices between filing issuers, holding slots fixed.

Every order has a fixed budget. The set of sessions and number of slots
come from the original signals, not from prices observed at execution.
No expectation across baskets is compounded into a tradable account.
"""
import argparse
from itertools import permutations
from pathlib import Path

import numpy as np
import pandas as pd

from gap_edges import long_history, short_history
from ledger import costs, PrintPair
from scoring import OUT, publish
from stats import circular, holm

RULES = ("N.up", "N.down", "N.break")
CASES = ("base", "stress_late")
SIGNAL = "date symbol cik accession gap early rv breakout".split()
KEYS = ["date", "symbol"]
COLUMNS = ["fills", "outages", "gross", "cost", "net"]
DOLLARS_PER_BP = 30_000 / 1e4


def disclosed(g, days):
    data = g[g.sec & g.accession.notna() & np.isfinite(g.rv)].copy()
    data["date"] = days[data.i]
    assert not data.duplicated(KEYS).any() and np.isfinite(data.early).all()
    return data


def prepare(x, rule):
    """Sort and filter an information set containing no future executions."""
    if rule == "N.break":
        flags = {"breakout": x.breakout}
    else:
        x = x[np.isfinite(x.gap)]
        move = x.gap if rule == "N.up" else -x.gap
        flags = {"gap": move.between(.02, .2), "drift": x.early.gt(0.)}
    flags["volume"] = x.rv.ge(2)
    mask = pd.DataFrame(flags, index=x.index)
    full = mask.all(axis=1)
    return mask.loc[x.date.isin(x.date[full])]


def weights(flags):
    """Return no-screen and ranked weights, plus exact additive differences.

    Rows must be sorted by decreasing relative volume, then ticker.
    A draw from m names has k/m inclusion probability for each name.
    """
    n, p = flags.shape
    valid = flags.all(axis=1)
    k = min(3, valid.sum())
    assert k > 0
    ranked = (valid & (valid.cumsum() <= k)).astype(float)
    eligible = {(): np.full(n, k/n)}
    marginals = np.zeros((p, n))
    orders = list(permutations(range(p)))
    for order in orders:
        old = ()
        for j in order:
            new = tuple(sorted((*old, j)))
            if new not in eligible:
                keep = flags[:, new].all(axis=1)
                eligible[new] = keep * (k/keep.sum())
            marginals[j] += eligible[new] - eligible[old]
            old = new
    lottery = eligible[tuple(range(p))]
    effects = np.vstack([marginals/len(orders), ranked-lottery])
    if not np.allclose(effects.sum(axis=0), ranked-eligible[()], rtol=0, atol=1e-14):
        raise ValueError("Unreconciled probability allocation")
    return k, int(valid.sum()), np.vstack([eligible[()], ranked, effects])


def ticket(o, short, case):
    q = min(int(9_000./o.c14), int(o.cap15))
    late = case == "stress_late"
    if short:
        fallback = not np.isfinite(o.x385)
        pair = PrintPair(o.o25 if late else o.o20, o.v25 if late else o.v20,
                         o.last if fallback else o.x385, o.v385, 390 if fallback else 385)
    elif late:
        pair = PrintPair(o.o20, o.v20, o.x387, o.v387, o.t387)
    else:
        pair = PrintPair(o.o16, o.v16, o.x385, o.v385, o.t385)
    if not q or not np.isfinite(pair.buy):
        return ("size" if not q else "missing_entry", 0, 0, 0., 0., 0.)
    assert pair.buy > 0 and pair.sell > 0 and pair.buy_volume > 0
    assert pair.sold == 390 or pair.sell_volume > 0
    debit, credit, detail = costs(q, pair, case, "stock")
    if debit > 10_000.:
        return ("budget", 0, 0, 0., 0., 0.)
    return "filled", q, int(pair.sold == 390), detail[0], sum(detail[1:]), credit-debit


def decisions(sample, reference):
    plan = []
    x = sample[SIGNAL].sort_values(["date", "rv", "symbol"], ascending=[True, False, True])
    for name in RULES:
        flags = prepare(x, name)
        expected = reference[reference.rule.eq(name) & reference.band.eq("regular")]
        expected = expected.sort_values(["date", "position"])[KEYS]
        actual = x.loc[flags.index[flags.all(axis=1)], KEYS]
        pd.testing.assert_frame_equal(actual.reset_index(drop=True), expected.reset_index(drop=True))
        for day, y in flags.groupby(x.date, sort=True):
            k, m, w = weights(y.to_numpy(dtype=bool))
            plan.append((name, day, y.index, k, m, w, (*y.columns, "rank")))
    return plan


def compute(window, data, marks, short, ref):
    plans = decisions(data, ref)
    # No execution fields reach the signal building functions.
    ids = np.unique(np.concatenate([row[2] for row in plans]))
    x = data.loc[ids, SIGNAL].copy()
    raw = data.loc[ids, ["c14", "cap15"]].join(marks, how="left", validate="1:1")
    rows = []
    for case in CASES:
        a = pd.DataFrame([ticket(o, short, case) for o in raw.itertuples()], index=ids,
                         columns=["reason", "qty", "outages", "gross", "cost", "net"])
        z = a.assign(fills=a.reason.eq("filled").astype(int))[COLUMNS].to_numpy(dtype=float)
        x = x.join(a.add_prefix(case+"_"))
        for rule, day, index, slots, count, matrix, factors in plans:
            outcome = matrix @ z[x.index.get_indexer(index)]
            rec = dict(window=window, rule=rule, scenario=case, date=day, slots=slots,
                       names=len(index), qualified=count)
            for tag, values in zip(("draw", "rank"), outcome[:2], strict=True):
                for label, amount in zip(COLUMNS, values, strict=True):
                    rec[tag+"_"+label] = amount
            for key, value in zip(factors, outcome[2:, -1], strict=True):
                rec[key+"_effect"] = value
            rows.append(rec)
    return x.assign(window=window).sort_values(KEYS), pd.DataFrame(rows)


def totals(events, calendars):
    effects = ["gap", "drift", "breakout", "volume", "rank"]
    records = []
    group = ["window", "scenario", "rule"]
    for (period, case, name), x in events.groupby(group, sort=False):
        dates = calendars[period]
        x = x.set_index("date")
        net = (x.rank_net-x.draw_net).reindex(dates, fill_value=0.) / DOLLARS_PER_BP
        assert x.index.isin(dates).all() and x.index.is_unique
        unit = len(dates)*DOLLARS_PER_BP
        row = dict(window=period, rule=name, scenario=case, sessions=len(dates),
                   order_days=len(x), slots=x.slots.sum(), choice_days=(x.names > x.slots).sum(),
                   rank_days=(x.qualified > x.slots).sum(), candidates=x.qualified.sum(),
                   available=x.names.sum(), rank_fills=x.rank_fills.sum(), draw_fills=x.draw_fills.sum(),
                   rank_outages=x.rank_outages.sum(), draw_outages=x.draw_outages.sum(),
                   rank_bp=x.rank_net.sum()/unit, draw_bp=x.draw_net.sum()/unit,
                   gross_difference_bp=(x.rank_gross-x.draw_gross).sum()/unit,
                   cost_difference_bp=(x.rank_cost-x.draw_cost).sum()/unit,
                   net_difference_bp=net.mean(), order_day_difference_bp=net.sum()/len(x))
        for f in effects:
            column = "rank_effect_bp" if f == "rank" else f+"_bp"
            row[column] = x[f+"_effect"].sum(min_count=1)/unit
        assert np.isclose(row["rank_bp"]-row["draw_bp"], row["net_difference_bp"], atol=1e-10)
        if period == "test":
            row.update(circular(net.to_numpy()/1e4))
        records.append(row)
    result = pd.DataFrame(records)
    keep = result.window.eq("test")
    assert keep.sum() == 6 and len(result) == 36
    result.loc[keep, "holm"] = holm(result.loc[keep, "p"])
    return result


def run(root=OUT, streams=None):
    if streams is None:
        streams = (long_history(True, disclosed), long_history(False, disclosed), short_history(disclosed))
    dest = root/"test"
    ref = pd.read_csv(dest/"capacity_candidates.csv.gz", parse_dates=["date"], keep_default_na=False)
    calendars, panels, logs = {}, [], []
    for stream in streams:
        for period, days, data, marks, cash in stream:
            calendars[period] = days
            t, d = compute(period, data, marks, cash is None, ref[ref.window.eq(period)])
            panels.append(t)
            logs.append(d)
            print("Reconciled earnings stock choices", period, len(t), len(d), flush=True)
    daily = pd.concat(logs, ignore_index=True)
    for name, table in [("tickets.csv.gz", pd.concat(panels, ignore_index=True)),
                        ("daily.csv.gz", daily), ("summary.csv", totals(daily, calendars))]:
        publish(table, dest/("component_"+name), precision="%.17g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
