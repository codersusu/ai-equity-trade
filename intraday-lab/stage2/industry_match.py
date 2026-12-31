"""Same-day controls with pre-trade SIC, membership and liquidity.

No fallback after observing future prices. The chosen peers are diagnostics,
not a trade list or a short book. The same peer can be matched several times.
"""
from collections import defaultdict
import math

import numpy as np
import pandas as pd

from ledger import CAL, WINDOWS, costs
from precision import means
from scoring import publish


def closest(stock, candidates, blocked):
    """Match within the already set date, membership and SIC2 cell."""
    if stock.sic <= 0 or stock.known <= 0 or not math.isfinite(stock.liquidity) or stock.liquidity <= 0:
        return None
    valid = [item for item in candidates if item.symbol not in blocked and item.known != stock.known and
             stock.liquidity*.5 <= item.liquidity <= 2*stock.liquidity]
    return min(valid, key=lambda x: (abs(math.log(x.liquidity/stock.liquidity)), x.symbol), default=None)


def setup(main):
    ordered = defaultdict(lambda: defaultdict(set))
    for label, sequence in main.items():
        if label.startswith(("N.", "X.")):
            for event in sequence:
                ordered[event.plan.day][label].add(event.plan.symbol)
    return ordered


def match_morning(panel, plans):
    use = ["i", "symbol", "known", "sp", "sic", "liquidity", "c14", "cap15"]
    day = panel.info
    choices = (day.sec & day.results.isna() & day.buy.isna() & day.eps.isna())
    control = defaultdict(list)
    for row in day.loc[choices, use].itertuples(index=False):
        control[(row.i, row.sp, row.sic//100)].append(row)
    index = day[use].set_index(["i", "symbol"], verify_integrity=True, drop=False)
    instruments = {}
    selected = []
    for i in panel.stats.i:
        for label, stocks in plans.get(i, {}).items():
            for s in sorted(stocks):
                stock = index.loc[(i, s)]
                group = (i, stock.sp, stock.sic//100)
                peer = closest(stock, control.get(group, []), stocks)
                if peer:
                    assert s != peer.symbol and peer.sic//100 == stock.sic//100
                    instruments[(i, s)] = stock
                    instruments[(i, peer.symbol)] = peer
                selected.append(dict(i=i, rule=label, symbol=s, peer=peer.symbol if peer else "",
                          same_bucket=int(peer is not None),
                          liquidity_ratio=peer.liquidity/stock.liquidity if peer else np.nan))
    return selected, instruments


def measure(row, prints):
    if prints.t385 != 385 or not np.isfinite(prints.o16):
        return np.nan, np.nan
    gross = 1e4*(prints.x385/prints.o16-1)
    q = min(int(9_000/row.c14), int(row.cap15))
    if q <= 0:
        return gross, np.nan
    from ledger import PrintPair
    marks = PrintPair(prints.o16, prints.v16, prints.x385, prints.v385, 385)
    before, after, _ = costs(q, marks, "base", "stock")
    if before > 10_000:
        return gross, np.nan
    return gross, (after-before)/(q*prints.o16)*1e4


def observe(panel, plans, trades):
    # The plan and the control are both fixed before looking at later prints.
    specs, instruments = match_morning(panel, plans)
    keys = ["i", "rule", "symbol"]
    t = trades[trades.rule.str.startswith(("N.", "X."))][keys+["window", "date", "gross_bp", "pnl"]]
    if t.empty:
        return pd.DataFrame()
    table = t.merge(pd.DataFrame(specs), how="left", on=keys, validate="1:1")
    assert table.same_bucket.notna().all()
    pairs = {key: measure(x, panel.prints.loc[key]) for key, x in instruments.items()}
    for stem, a in [("stock", "symbol"), ("peer", "peer")]:
        values = [pairs.get((day, s), (np.nan, np.nan)) if available else (np.nan, np.nan)
                  for day, s, available in zip(table.i, table[a], table.same_bucket, strict=True)]
        table[[stem+"_move", stem+"_net"]] = np.array(values)
    good = table.stock_move.notna()
    np.testing.assert_allclose(table.loc[good, "stock_move"], table.loc[good, "gross_bp"], atol=1e-8)
    table["gross_delta"] = table.stock_move-table.peer_move
    table["net_delta"] = table.stock_net-table.peer_net
    return table


def estimate(g, name, dates):
    """Give each matched date equal weight; resample the whole date axis."""
    observed = g.groupby("date")[name].mean().reindex(dates)
    count = observed.notna().sum()
    delta = observed.mean()
    if count < 10:
        return count, delta, np.nan, np.nan
    # Calling means twice with identical n/block guarantees the same draws.
    numer = means(observed.fillna(0.).to_numpy(), 20, 20000)
    denom = means(observed.notna().to_numpy(dtype=float), 20, 20000)
    has = denom > 1e-10
    low, high = np.quantile(numer[has]/denom[has], [.025, .975])
    return count, delta, low, high


def report(rows, out):
    evidence = pd.concat(rows, ignore_index=True)
    stats = []
    for (w, name), t in evidence.groupby(["window", "rule"]):
        start, end = WINDOWS[w]
        dates = CAL.dates[(CAL.dates >= start) & (CAL.dates <= end)]
        keep = t.gross_delta.notna()
        matched = t[keep]
        q = dict(window=w, rule=name, trades=len(t), pre_match=t.same_bucket.sum(), pairs=keep.sum(),
                  coverage_pct=100*keep.mean(), unique_peers=matched.peer.nunique(),
                  reused=len(matched)-len(matched.drop_duplicates(["date", "peer"])),
                  paired_stock_gross_bp=matched.stock_move.mean(), paired_peer_gross_bp=matched.peer_move.mean(),
                  unpaired_pnl_usd=t.loc[~keep, "pnl"].sum(), paired_pnl_usd=matched.pnl.sum())
        for field in ("gross_delta", "net_delta"):
            metrics = estimate(t, field, dates)
            q.update({field+"_"+x: v for x, v in zip(["days", "bp", "lo_bp", "hi_bp"], metrics, strict=True)})
        stats.append(q)
    publish(pd.DataFrame(stats), out/"industry_matches.csv")
    use = ["window", "date", "rule", "symbol", "peer", "same_bucket", "liquidity_ratio",
           "gross_delta", "net_delta"]
    publish(evidence[use], out/"industry_pairs.csv.gz")
