"""Independent chronological ETF decisions on the reduced minute observations.

Use completed observations only. Compute band history via bounded deques,
walk the stops forward and retain an order even when no fill later occurs.
The monthly minute reduction and XNYS calendar remain common inputs.
"""
import argparse
from collections import defaultdict, deque
from pathlib import Path

import numpy as np
import pandas as pd

from fund_rules import load_bars
from inputs import CACHE, HOME, PARENT
from ledger import CAL, WINDOWS
from panels import read_panel
from pools import EQUITY, GROUPS, all_daily
from scoring import OUT, publish


def unpack(panel, cut):
    rows = {}
    for key, items in panel.items():
        obs = {}
        for record in items:
            p = record.plan
            if p.day < cut:
                assert p.entry == p.decide+1
                obs[p.day, p.symbol] = (p.decide, p.exit, p.reference, p.cap)
        rows[key] = obs
    return rows


def add(target, tag, b, d, sym, decide, exit_at):
    close = b.close[d, decide-1]
    if not np.isfinite(close):
        return
    volume = sum(v for v in b.volume[d, max(0, decide-5):decide] if np.isfinite(v))
    key = (d, sym)
    assert key not in target[tag]
    target[tag][key] = (int(decide), int(exit_at), float(close), int(volume*.01))


def band_decision(b, d, prev, history):
    # Evaluate each boundary using its own 14 previous full-session changes.
    # A missing minute breaks the cumulative VWAP for the rest of the day.
    opening = b.open[d, 0]
    points = np.arange(30, 361, 30)
    observed = np.abs(b.close[d, points-1]/opening-1)
    ready = len(history) == 14 and np.isfinite(opening+prev)
    if ready:
        threshold = max(opening, prev)*(1+np.mean(np.stack(history), axis=0))
    history.append(observed)
    if not ready:
        return None
    opened = None
    amount, shares = 0., 0.
    for j, k in enumerate(points):
        block = slice(k-30, k)
        prices = (b.high[d, block]+b.low[d, block]+b.close[d, block])/3
        v = b.volume[d, block]
        amount += np.dot(prices, v)
        shares += v.sum()
        px = b.close[d, k-1]
        qualify = bool(px > threshold[j] and px > amount/shares)
        if opened is not None and not qualify:
            return opened, k+1
        if opened is None and qualify:
            opened = k
        if not np.isfinite(amount):
            break
    return (opened, 385) if opened is not None else None


def reconstruct(end):
    b = load_bars(end)
    days = CAL.dates[:end]
    daily = all_daily()
    dist, changes = {}, {}
    for s, frame in daily.items():
        q = frame.reindex(days)
        ratio = (1-q.dividend/q.close.shift()).where(q.split.eq(1))
        dist[s] = ratio.values
        changes[s] = ((q.close+q.dividend)/q.close.shift()).values
    meetings = set(pd.read_csv(PARENT/"fomc.csv").date)
    releases = set(pd.read_csv(HOME/"bls_inputs.csv").date)
    history = {s: deque(maxlen=14) for s in EQUITY}
    growth = {}
    counts = defaultdict(int)
    single = {f"{g}.{s}": {} for g in ("B", "V", "F", "M") for s in EQUITY}
    primary = {k: {} for k in ("B.3", "B.12", "B.30", "B.39", "H.bls", "H.fed", "H.panic", "P.end")}
    names = [s for group in ("core", "sector", "style", "industry", "overseas")
             for s in GROUPS[group]]
    core = names[:3]
    assert len(names) == len(set(names)) == 39
    for d, date in enumerate(days):
        label = date.strftime("%Y-%m-%d")
        month = label[:7]
        counts[month] += 1
        last = d+1 == len(CAL.dates) or CAL.dates[d+1].month != date.month
        if counts[month] == 1:
            growth = {"SPY": 1., "TLT": 1.}
        # Only yesterday's relative return is known at 15:00.
        deficit = growth["SPY"]-growth["TLT"]
        for s in growth:
            growth[s] *= changes[s][d]
        if not CAL.full[d]:
            continue

        def anchor(sym):
            if d == 0:
                return np.nan
            return b[sym].close[d-1, 389]*dist[sym][d]

        for s in names:
            if counts[month] <= 3 or last:
                add(single, "M."+s, b[s], d, s, 4, 385)
            if label in meetings and label >= "2015-01-01":
                add(single, "F."+s, b[s], d, s, 4, 260)
            intent = band_decision(b[s], d, anchor(s), history[s])
            if intent is not None:
                add(single, "V."+s, b[s], d, s, *intent)
        moves = {s: b[s].close[d, 59]/b[s].close[d, 0]-1 for s in names}
        if all(moves[s] > 0 for s in core):
            for size in (3, 12, 30, 39):
                available = sorted(s for s in names[:size] if np.isfinite(moves[s]))
                winner = max(available, key=moves.get)
                add(primary, f"B.{size}", b[winner], d, winner, 60, 386)
            for s in names:
                add(single, "B."+s, b[s], d, s, 60, 386)
        if last and deficit <= -.02:
            add(primary, "P.end", b["SPY"], d, "SPY", 330, 385)
        if d and changes["SPY"][d-1]-1 <= -.02 and all(
                b[s].close[d, 14] > b[s].open[d, 0] for s in core):
            add(primary, "H.panic", b["SPY"], d, "SPY", 15, 385)
        if label in meetings and label >= "2015-01-01" and all(
                b[s].close[d, 284] > b[s].close[d, 269] for s in core):
            add(primary, "H.fed", b["QQQ"], d, "QQQ", 285, 385)
        if (label in releases and b["SPY"].close[d, 14] > anchor("SPY")
                and b["TLT"].close[d, 14] > anchor("TLT")
                and b["QQQ"].close[d, 14] > b["QQQ"].open[d, 0]):
            add(primary, "H.bls", b["QQQ"], d, "QQQ", 15, 385)
    for k in ("M.QQQ", "F.SPY", "V.SPY"):
        primary[k] = single[k].copy()
    for family in ("M", "V", "F"):
        for group, names in GROUPS.items():
            if group != "reference":
                primary[f"{family}.{group}"] = {key: v for s in names
                                    for key, v in single[f"{family}.{s}"].items()}
    for r in pd.read_csv(OUT/"selection.csv").itertuples():
        primary[r.account] = single[r.rule].copy()
    return primary, single


def compare(original, manual, kind, end):
    rows = []
    actual = unpack(original, end)
    for rule in sorted(manual):
        m, a = manual[rule], actual[rule]
        if m.keys() != a.keys():
            raise ValueError(f"{rule} selections differ: {list(m.keys() ^ a.keys())[:5]}")
        for key in m:
            if m[key] != a[key]:
                raise ValueError(f"{rule} {key} {m[key]} vs {a[key]}")
        rows.append(dict(kind=kind, rule=rule, full_sessions=int(CAL.full[:end].sum()), confirmed=len(m)))
    return pd.DataFrame(rows)


def run(root=OUT):
    cut = len(CAL.before(WINDOWS["test"][1]).dates)
    results = []
    for group, calc in zip(["primary", "single"], reconstruct(cut), strict=True):
        expected = read_panel(CACHE/"runs"/"test"/(group+".parquet"))
        results.append(compare(expected, calc, group, cut))
    out = pd.concat(results, ignore_index=True)
    assert len(out) == 30+156
    publish(out, root/"test"/"fund_asof.csv")
    print("Independently checked", out.confirmed.sum(), "instructions across", len(out), "accounts")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    run(**vars(cli.parse_args()))
