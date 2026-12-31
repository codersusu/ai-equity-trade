"""Re-rank from immutable priority numbers and public dates, no prices."""
import argparse
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

from verify_edges import references
from verify_extra import HOME, agree, read

WINDOWS = ["earlier", "develop", "validate", "test", "summer", "later"]
NAMES = ["N.up", "N.down", "N.break"]
LIMITS = ["original", "filed", "evening", "hour"]
CASES = ["base", "stress", "stress_late"]
IDS = ["date", "symbol"]
INDEX = ["window", "rule"]


def facts(root):
    labels = read(HOME/"filing_days.csv.gz")
    index = ["date", "cik", "accession"]
    assert not labels.duplicated(index[1:]).any()
    assert not labels.duplicated(index[:2]).any()
    # ISO local time strings, so no timezone or UTC conversions are needed.
    pages = read(HOME/"accepted_facts.csv.gz")
    t = labels[labels.page_filed.notna()].merge(
        pages[["cik", "accession", "detail_et"]], on=index[1:], validate="1:1", how="outer")
    assert len(t) == 2081 and t.accepted.eq(t.detail_et).all()
    result = np.select([labels.filed.isna(), labels.filed.fillna("").lt(labels.date),
                        labels.filed.eq(labels.date)], ["missing", "prior", "same"], default="after")
    labels["file_status"] = result
    assert labels.accepted.le(labels.date+" 09:15:00").all()
    labels["after_hours"] = labels.accepted.lt(labels.date) & labels.accepted.str[-8:].gt("17:30:00")
    labels["short_notice"] = labels.accepted.gt(labels.date+" 08:45:00")
    labels["allowed"] = labels.file_status.isin(["same", "prior"])
    main = read(root/"test/release_reach.csv.gz")
    base = main[index+["window"]].merge(labels, on=index, validate="1:1")
    assert len(base) == len(main) == 182259
    coverage = read(root/"test/availability_coverage.csv")
    assert len(coverage) == 12 and coverage.records.sum() == len(base)
    assert not coverage.duplicated(["window", "file_status"]).any()
    for r in coverage.itertuples():
        g = base[base.window.eq(r.window) & base.file_status.eq(r.file_status)]
        assert (r.records, r.issuers, r.dates) == (len(g), g.cik.nunique(), g.date.nunique())
        assert (r.after_hours, r.short_notice) == (g.after_hours.sum(), g.short_notice.sum())
        assert r.page_checked == g.page_filed.notna().sum()
        assert r.different == (g.page_filed.notna() & g.page_filed.ne(g.filed)).sum()
    return labels


def run(root):
    if not __debug__:
        raise AssertionError("Assertions required")
    labels = facts(root)
    target = root/"test"
    raw = read(target/"capacity_candidates.csv.gz")
    raw = raw[raw.rule.isin(NAMES) & raw.band.eq("regular")].sort_values(INDEX+["date", "position"])
    cols = INDEX+IDS+["position"]
    candidates = read(target/"availability_candidates.csv.gz").sort_values(INDEX+["date", "position"])
    pd.testing.assert_frame_equal(candidates[cols].reset_index(drop=True), raw[cols].reset_index(drop=True))
    assert candidates["rank"].eq(candidates.groupby(INDEX+["date"]).cumcount()+1).all()
    compare = candidates.merge(labels, on=["date", "accession", "cik"], validate="m:1", suffixes=("", "_ref"))
    assert len(compare) == len(candidates)
    for k in ("file_status", "allowed", "after_hours", "short_notice"):
        assert compare[k].eq(compare[k+"_ref"]).all()
    orders = read(target/"availability_orders.csv.gz")
    daily = read(target/"availability_daily.csv.gz")
    stats = read(target/"availability_summary.csv").set_index(INDEX+["mode", "scenario"])
    assert stats.index.is_unique and set(stats.index) == set(product(WINDOWS, NAMES, LIMITS, CASES))
    assert not daily.date.duplicated().any() and len(daily) == 3703 and len(daily.columns) == 38
    assert not orders.duplicated(INDEX+["mode"]+IDS).any()
    assert orders.reason.eq("filled").equals(orders.qty.gt(0))
    assert orders.qty.ge(0).all() and orders.costs.ge(0).all()
    agree(orders.gross-orders.costs, orders.pnl, 1.e-7)
    assert len(orders) == stats.xs("base", level="scenario").signals.sum()
    grouped = orders.groupby(INDEX+["mode"])
    for w in WINDOWS:
        days = daily[daily.window.eq(w)].set_index("date")
        control, success, failure = references(root, w)
        assert pd.DatetimeIndex(days.index).equals(control.index)
        for rule in NAMES:
            ex = success[success.rule.eq(rule)].set_index(IDS).sort_index()
            skips = failure[failure.rule.eq(rule)].set_index(IDS)
            previous = ex.index.union(skips.index)
            x = candidates[candidates.window.eq(w) & candidates.rule.eq(rule)]
            for j, mode in enumerate(LIMITS):
                t = x
                if j >= 1:
                    t = t[t.allowed]
                if j >= 2:
                    t = t[~t.after_hours]
                if j == 3:
                    t = t[~t.short_notice]
                best = t[t.groupby("date").position.rank() <= 3].set_index(IDS).sort_index()
                detail = grouped.get_group((w, rule, mode)).set_index(IDS).sort_index()
                assert detail.index.equals(best.index)
                for k in ["cik", "accession", "rank"]:
                    assert detail[k].equals(best[k])
                gained = detail.groupby(level="date").pnl.sum().reindex(days.index, fill_value=0.)
                nav = 30000.+gained.cumsum()
                assert nav.gt(0).all()
                tag = rule+"/"+mode+"/"
                agree(gained/nav.shift(fill_value=30000.), days[tag+"base"], 1e-12)
                if j == 0:
                    traded = detail[detail.qty.gt(0)]
                    assert traded.index.equals(ex.index)
                    agree(traded.qty, ex.qty)
                    agree(traded.pnl, ex.pnl)
                    assert detail.loc[skips.index, "reason"].eq(skips.reason).all()
                for case in CASES:
                    s = stats.loc[(w, rule, mode, case)]
                    assert s.candidates == len(t) and s.signals == len(detail) == s.missed+s.trades
                    assert s.removed == len(previous.difference(detail.index))
                    assert s.added == len(detail.index.difference(previous))
                    y = days[tag+case]
                    assert s.days == len(y) and y.notna().all() and y.gt(-1.).all()
                    if case == "base":
                        assert s.trades == detail.qty.gt(0).sum()
                        assert s.active == detail[detail.qty.gt(0)].index.get_level_values("date").nunique()
                        agree([s.net_usd, s.gross_usd, s.costs_usd], [detail.pnl.sum(),
                              detail.gross.sum(), detail.costs.sum()])
                    if j == 0:
                        agree(y, control[rule+"/"+case], 1.e-12)
                    path = np.cumprod(np.r_[1., 1.+y.to_numpy()])
                    agree([s.total_pct, s.max_dd_pct, s.ex_five_pct, s.net_usd, s.net_usd],
                          [100.*(path[-1]-1), 100.*(path/np.maximum.accumulate(path)-1.).min(),
                           (np.prod(1.+np.sort(y.to_numpy())[:-5])-1.)*100,
                           (path[-1]-1.)*30000., s.gross_usd-s.costs_usd])
    print("Independently checked 182259 issuer days and all", len(stats), "dissemination paths")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    run(cli.parse_args().out)
