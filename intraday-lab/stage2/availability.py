"""Late public dissemination stress, preregistered after original results (§37).

Filing Date is a retrospective safety veto, not a contemporaneous signal.
No assertion of when a filing first reached an investor. The right edge is
the 09:45 New York decision on both one-minute and five-minute panels.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import availability_io as source
import opening_capacity as cap
from scoring import OUT, publish

RULES = ("N.up", "N.down", "N.break")
MODES = ("original", "filed", "evening", "hour")
CASES = ("base", "stress", "stress_late")
KEY = ["date", *source.KEY]


def flags(x):
    y = x.copy()
    d = y.accepted.dt.normalize()
    eve = d.lt(y.date) & y.accepted.gt(d+pd.Timedelta(hours=17, minutes=30))
    recent = y.accepted.gt(y.date+pd.Timedelta(hours=8, minutes=45))
    # Do not backfill the bulk registry selectively with pages of successful
    # trades; a missing date must be missing even if the outcome is known.
    y["file_status"] = np.select([y.filed.lt(y.date), y.filed.eq(y.date), y.filed.gt(y.date)],
                                 ["prior", "same", "after"], default="missing")
    y["after_hours"] = eve
    y["short_notice"] = recent
    y["allowed"] = y.filed.le(y.date)
    return y


def eligible(t, mode):
    if mode not in MODES:
        raise ValueError(mode)
    if mode == "original":
        return t
    g = t[t.allowed]
    if mode in ["evening", "hour"]:
        g = g[~g.after_hours]
    if mode == "hour":
        g = g[~g.short_notice]
    return g


def evidence(all_dates, root):
    f = pd.read_csv(root/"test/release_reach.csv.gz", parse_dates=["date"], usecols=KEY+["window"])
    history = f.merge(all_dates, on=KEY, how="left", validate="1:1")
    assert len(history) == 182259 and history.file_status.notna().all()
    rows = []
    for window, t in history.groupby("window"):
        for status in ("prior", "same", "after", "missing"):
            sub = t[t.file_status.eq(status)]
            rows.append(dict(window=window, file_status=status, records=len(sub),
                        issuers=sub.cik.nunique(), dates=sub.date.nunique(),
                        after_hours=sub.after_hours.sum(), short_notice=sub.short_notice.sum(),
                        page_checked=sub.page_filed.notna().sum(),
                        different=(sub.page_filed.notna() & sub.page_filed.ne(sub.filed)).sum()))
    return pd.DataFrame(rows)


def candidates(panel, rule, dates):
    items = cap.ranked(panel, rule)
    z = items[items.band.eq("regular")].copy()
    keep = z[["date", "symbol", "position"]].join(panel[source.KEY], validate="1:1")
    keep["link"] = keep.index
    data = keep.merge(dates, on=KEY, how="left", sort=False, validate="1:1").set_index("link")
    assert data.index.tolist() == z.index.tolist() and data.file_status.notna().all()
    data["rank"] = data.groupby("date", sort=False).cumcount()+1
    assert data.index[data["rank"].le(3)].tolist() == cap.top(items, "original").tolist()
    return data


def apply(root, stream, overlay):
    rows, logs, universe, daily = [], [], [], []
    for window, days, panel, marks, cash in stream:
        ref = cap.controls(root, window)
        assert ref[0].index.equals(days)
        paths = {}
        selected = {k: candidates(panel, k, overlay) for k in RULES}
        for mode in MODES:
            for rule in RULES:
                candidates_ = selected[rule]
                if mode == "original":
                    universe.append(candidates_.drop(columns=["accepted", "filed", "page_filed"]).assign(
                        window=window, rule=rule))
                valid = eligible(candidates_, mode)
                ix = valid.groupby("date", sort=False).head(3).index
                base = candidates_.index[candidates_["rank"].le(3)]
                assert set(valid.index.intersection(base)).issubset(ix)
                orders = panel.loc[ix].assign(rule=rule)
                fixed = (list(cap.pools.attach(orders, marks, rule)) if cash is not None
                         else orders.join(marks, validate="1:1"))
                for case in CASES:
                    r, fills, misses = cap.account(fixed, rule, case, days, cash)
                    assert r.index.equals(days) and len(fills)+len(misses) == len(ix)
                    ledger = cap.orders_frame(fills, misses)
                    if mode == "original":
                        cap.reconcile(window, ref, rule, case, r, fills, misses)
                    key = dict(window=window, rule=rule, mode=mode)
                    paths[f"{rule}/{mode}/{case}"] = r
                    if case == "base":
                        cols = ["date", "symbol", "rank", "cik", "accession"]
                        log = ledger.merge(candidates_.loc[ix, cols], how="left", on=cap.KEYS, validate="1:1")
                        assert log["rank"].notna().all()
                        logs.append(log.assign(**key))
                    e = np.cumprod(np.r_[1., 1.+r.to_numpy()])
                    amount = ledger.pnl.sum()
                    np.testing.assert_allclose((e[-1]-1)*30000, amount, atol=1e-6, rtol=1e-12)
                    rows.append(dict(**key, scenario=case, days=len(r), candidates=len(valid),
                        signals=len(ix), added=(~ix.isin(base)).sum(), removed=(~base.isin(ix)).sum(),
                        trades=len(fills), active=fills.date.nunique(), missed=len(misses),
                        gross_usd=ledger.gross.sum(), costs_usd=ledger.costs.sum(), net_usd=amount,
                        total_pct=(e[-1]-1)*100, max_dd_pct=(e/np.maximum.accumulate(e)-1).min()*100,
                        ex_five_pct=((1+r.drop(r.nlargest(5).index)).prod()-1)*100))
            if mode == "original":
                print(window, "all original daily controls and base orders reproduced", flush=True)
        daily.append(pd.DataFrame(paths).reset_index(names="date").assign(window=window))
        print(window, len(paths), "daily paths", flush=True)
    return rows, logs, universe, daily


def run(root=OUT, streams=None):
    a = flags(source.run(root))
    coverage = evidence(a, root)
    if streams is None:
        streams = (cap.long_history(True, cap.broad), cap.long_history(False, cap.broad),
                   cap.short_history(cap.broad))
    groups = [apply(root, stream, a) for stream in streams]
    results, logs, universe, daily = [sum(items, []) for items in zip(*groups, strict=True)]
    folder = root/"test"
    publish(coverage, folder/"availability_coverage.csv")
    publish(pd.DataFrame(results), folder/"availability_summary.csv", precision="%.14g")
    publish(pd.concat(logs, ignore_index=True), folder/"availability_orders.csv.gz", precision="%.13g")
    publish(pd.concat(universe, ignore_index=True), folder/"availability_candidates.csv.gz")
    publish(pd.concat(daily, ignore_index=True), folder/"availability_daily.csv.gz", precision="%.16g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
