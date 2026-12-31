"""Exact expected contribution of additional ETF choices, conditional on the same clock.

This is a fixed-notional attribution. All selection weights are functions
only of the roster and the first hour. Missing execution never causes a redraw.
No data are requested beyond those used for the rolling ETF accounts.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from dynamic import CORE, ROSTER, SPLIT, data, observation
from ledger import CAL, ETF_CLASS, costs, window_days
from pools import EQUITY
from scoring import OUT, infer, publish
from size_attribution import FRESH, breadth_weights

RULES = ("B.3", "B.39", "B.liquid", "B.all")
ADDS = (9, 27, 36)
GROUPS = RULES+tuple(n+".random" for n in RULES)+tuple("draw"+str(k) for k in ADDS)
TASKS = ([("draw"+str(k), "B.3") for k in ADDS] +
         [(n, "draw36") for n in ("B.all", "B.liquid", "B.39")] +
         [(n, n+".random") for n in RULES])
COSTS = ("normal", "flat3", "flat8")
METRICS = ("filled", "missing", "size", "budget", "unresolved", "gross_bp", "cost_bp", "net_bp")


def weights(hour, alternatives):
    """Outputs a matrix with one row per distribution, columns in deterministic rank order."""
    if not all(hour.get(s, -np.inf) > 0. for s in CORE):
        return [], None
    ranked = sorted(hour, key=lambda s: (-hour[s], s))
    k = len(RULES)
    matrix = np.zeros((len(GROUPS), len(ranked)))
    universe = [CORE, EQUITY, CORE.union(alternatives[:36]), CORE.union(alternatives)]
    for j, subset in enumerate(universe):
        idx = [h for h, s in enumerate(ranked) if s in subset]
        matrix[j, idx[0]] = 1.
        matrix[k+j, idx] = 1./len(idx)
    # The best core member wins iff no better, observable outsider was
    # drawn. Missing names still count in the denominator of the lottery.
    q = int(matrix[0].argmax())
    better = [j for j in range(q) if ranked[j] in universe[3]]
    n = len(alternatives)
    for i, size in enumerate(ADDS):
        matrix[2*k+i, [q]+better] = breadth_weights(n, min(n, size), len(better))
    assert np.all(matrix >= 0.) and np.allclose(matrix.sum(axis=1), 1., atol=1e-13, rtol=0.)
    return ranked, matrix


def outcomes(obs):
    """One ticket per draw. Entries use settled cash, gross at the printed marks."""
    p, pair = obs.plan, obs.base
    quantity = min(int(.90*FRESH/p.reference), p.cap)
    v = np.zeros((len(COSTS), len(METRICS)))
    if quantity <= 0 or not np.isfinite(pair.buy):
        v[:, 2 if not quantity else 1] = 1.
        return v
    for j, fee in enumerate(COSTS):
        case = "stress" if fee == "flat8" else "base"
        group = ETF_CLASS.get(p.symbol, "stock") if fee == "normal" else "industry"
        debit, credit, detail = costs(quantity, pair, case, group)
        if debit > FRESH:
            v[j, 3] = 1.
            continue
        v[j, :5] = [1., 0., 0., 0., float(pair.sold == 390)]
        v[j, 5:] = np.array([detail[0], sum(detail[1:]), credit-debit])*1e4/FRESH
    return v


def decisions(root):
    """Use past audit files for equality tests only, never for voting."""
    folder = root/"test"
    parts = []
    for w in SPLIT:
        base = root/("test" if w == "test" else "validate")/w
        parts.extend(base/f for f in ("trades.csv.gz", "missed.csv.gz"))
    parts.extend(folder/f for f in ("rolling_trades.csv.gz", "rolling_missed.csv"))
    rows = pd.concat([pd.read_csv(f, usecols=["rule", "date", "symbol"], keep_default_na=False,
                                  parse_dates=["date"]) for f in parts], ignore_index=True)
    ref = rows[rows.rule.isin(RULES)].pivot(index="date", columns="rule", values="symbol")[list(RULES)]
    assert not ref.isna().any().any()
    return ref


def attribution(root):
    members = pd.read_csv(ROSTER, keep_default_na=False)
    members = members[members.decision.eq("eligible")].sort_values(["month", "position"])
    groups = []
    for month, z in members.groupby("month"):
        panel = pd.read_parquet(data.FOLDER/f"{month}.parquet")
        assert not panel.duplicated(["date", "symbol"]).any()
        alternatives = z.symbol.tolist()
        assert CORE.isdisjoint(alternatives) and len(alternatives) == len(set(alternatives))
        for day, book in panel.groupby("date", sort=True):
            i = int(CAL.dates.get_loc(day))
            quotes = {r.symbol: r.c59/r.c0-1 for r in book[["symbol", "c0", "c59"]].itertuples()
                      if np.isfinite(r.c0) and np.isfinite(r.c59)}
            names, probs = weights(quotes, alternatives)
            if not names:
                continue
            winners = [names[a] for a in probs[:4].argmax(axis=1)]
            groups.append((day, i, names, quotes, probs, book, winners, len(alternatives)))
    tested = pd.DataFrame([x[6] for x in groups], index=[x[0] for x in groups], columns=RULES)
    pd.testing.assert_frame_equal(tested, decisions(root), check_names=False)
    print("All", tested.size, "decisions agree, including missed entries", flush=True)
    out = []
    for date, idx, names, hour, weights_, panel, winners, n in groups:
        rows = {r.symbol: r for r in panel.itertuples(index=False)}
        values = np.stack([outcomes(observation(rows[s], idx, "B.all", hour[s])) for s in names])
        results = (weights_ @ values.reshape(len(names), -1)).reshape(len(GROUPS), len(COSTS), -1)
        for k, rule in enumerate(GROUPS):
            for j, tier in enumerate(COSTS):
                out.append((date, rule, tier, n, winners[k] if k < 4 else "", *results[k, j]))
    return pd.DataFrame(out, columns=["date", "rule", "tier", "alternatives", "selected", *METRICS])


def summarize(table):
    summary, contrasts, years = [], [], []
    for window in SPLIT:
        dates = CAL.dates[window_days(window)]
        for tier in COSTS:
            z = table.loc[table.tier.eq(tier) & table.date.isin(dates)]
            for name, g in z.groupby("rule"):
                row = dict(window=window, tier=tier, rule=name, days=len(dates), signals=len(g))
                for metric in METRICS:
                    row["signal_"+metric] = g[metric].mean()
                    if metric.endswith("_bp"):
                        row["day_"+metric] = g[metric].sum()/len(dates)
                summary.append(row)
            active = z.pivot(index="date", columns="rule", values="net_bp")
            assert not active.isna().any().any()
            net = active.reindex(dates, fill_value=0.)
            diffs = {}
            for lhs, rhs in TASKS:
                name = lhs+" vs "+rhs
                x = net[lhs]-net[rhs]
                diffs[name] = x*1e-4
                leave = []
                for year, part in x.groupby(dates.year):
                    skip = x[dates.year != year]
                    leave.append(skip.mean())
                    ys = (active.index.year == year).sum()
                    years.append(dict(window=window, tier=tier, pair=name, year=year, days=len(part),
                                      signals=ys, day_bp=part.mean(), ex_year_bp=skip.mean()))
                contrasts.append(dict(window=window, tier=tier, pair=name, days=len(dates), signals=len(active),
                                      signal_bp=x.sum()/len(active), day_bp=x.mean(),
                                      ex_year_low_bp=min(leave), ex_year_high_bp=max(leave)))
            if window == "test" and tier == "normal":
                inference = infer(diffs, "historical_breadth")
    return [pd.DataFrame(q) for q in (summary, contrasts, years, inference)]


def run(root=OUT):
    daily = attribution(root)
    results = [daily]+summarize(daily)
    for label, frame in zip(("daily.csv.gz", "summary.csv", "pairs.csv", "years.csv", "inference.csv"),
                            results, strict=True):
        publish(frame, root/"test"/("breadth_"+label), precision="%.17g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
