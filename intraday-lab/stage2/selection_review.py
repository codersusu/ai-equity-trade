"""Persistence across the original 39 individual ETF accounts.

The cross-sectional labels use earlier periods only. Later daily returns
belong to separately funded, existing accounts. Neither the cohort average
nor the high-minus-low statistic is simulated as an additional strategy.
"""
from pathlib import Path
import argparse

import numpy as np
import pandas as pd

from inputs import CACHE
from ledger import replay
from panels import read_panel
from scoring import COSTS, FAMILIES, OUT, publish
from stats import circular, holm


def path_for(root, period):
    return root/("test" if period == "test" else "validate")/period


def cohorts(summary, family):
    """Use complete earlier reports only. Ties are settled by symbol."""
    old = summary[summary.rule.str.startswith(family+".")].copy()
    assert len(old) == 39 and old.rule.is_unique
    keep = old[old.active.ge(20) & old.sharpe.notna()].sort_values(
        ["sharpe", "rule"], ascending=[False, True])
    n, m = len(keep), len(keep)//3
    if not m:
        raise ValueError(f"{family}: too few eligible funds")
    rank = dict(zip(keep.rule, range(1, n+1), strict=True))
    old["prior_rank"] = old.rule.map(rank)
    old["sample"] = np.select([old.prior_rank.isna(), old.prior_rank.le(m),
                               old.prior_rank.gt(n-m)], ["excluded", "top", "bottom"], "middle")
    return old.set_index("rule")[["active", "sharpe", "prior_rank", "sample"]].sort_index()


def prior_groups(root):
    frames = []
    for period in ("develop", "validate"):
        data = pd.read_csv(path_for(root, period)/"single.csv")
        for family in FAMILIES:
            frame = cohorts(data, family)
            frames.append(frame.assign(sort_period=period, family=family))
    return pd.concat(frames).reset_index()


def day_averages(root, later):
    """Decompose a realised return, keeping the underlying shares unchanged."""
    scope = "test" if later == "test" else "validate"
    daily = pd.read_csv(path_for(root, later)/"single_daily.csv.gz", index_col="date",
                        parse_dates=True, float_precision="round_trip")
    single = read_panel(CACHE/"runs"/scope/"single.parquet")
    records = []
    for k in daily:
        ledger = replay(single[k], 1, later)
        np.testing.assert_allclose(ledger.daily.ret, daily[k], atol=1e-14)
        x = ledger.trades
        assert x.date.is_unique
        day = x.set_index("date")[["gross", *COSTS]].reindex(daily.index, fill_value=0.)
        columns = day.div(ledger.daily.nav, axis=0).mean()*1e4
        np.testing.assert_allclose(columns.gross-columns[COSTS].sum(), daily[k].mean()*1e4, atol=1e-10)
        records.append(dict(rule=k, **columns, net=daily[k].mean()*1e4,
                            active=len(x), unresolved=int(x.outage.sum())))
    return daily, pd.DataFrame(records).set_index("rule")


def compare(groups, later, daily, attr):
    info, tests = [], []
    for (period, f), t in groups.groupby(["sort_period", "family"]):
        if period == later:
            continue
        assert later == "test" or (period == "develop" and later == "validate")
        label = dict(sort_period=period, outcome=later, family=f)
        ordered = t.set_index("rule")
        chosen = ordered[ordered.prior_rank.notna()]
        n = len(chosen)
        future = attr.loc[chosen.index]
        rho = (-chosen.prior_rank).corr(future.net.rank())
        portfolios = {}
        for group in ("top", "middle", "bottom", "excluded"):
            names = ordered.index[ordered["sample"] == group]
            if not len(names):
                continue
            avg = portfolios[group] = daily[names].mean(axis=1)
            part = attr.loc[names]
            total = ((1+daily[names]).prod()-1)*100
            info.append(dict(**label, sample=group, eligible=n, accounts=len(names), rho=rho,
                no_trade=int(part.active.eq(0).sum()), positive=int(total.gt(0).sum()),
                mean_account_cagr_pct=100*np.expm1(np.log1p(daily[names]).mean(0)*252).mean(),
                median_total_pct=total.median(), **{c+"_bp": part[c].mean() for c in ["gross", *COSTS]},
                daily_net_bp=avg.mean()*1e4, mean_active=part.active.mean(), unresolved=part.unresolved.sum()))
        for term, vec in {"top": portfolios["top"], "top_minus_bottom":
                          portfolios["top"]-portfolios["bottom"]}.items():
            tests.append(dict(**label, contrast=term, days=len(vec), daily_bp=vec.mean()*1e4,
                              **circular(vec)))
    return info, tests


def run(root=OUT, pilot=False):
    groups = prior_groups(root)
    if pilot:
        daily, attr = day_averages(root, "validate")
        info, tests = compare(groups, "validate", daily, attr)
        print(pd.DataFrame(tests).round(4).to_string(index=False))
        return
    folder = root/"test"
    pd.testing.assert_frame_equal(groups, pd.read_csv(OUT/"leadership_groups.csv"))
    publish(groups, root/"leadership_groups.csv")
    detail, checks, audits = [], [], []
    for w in ("validate", "test"):
        daily, attr = day_averages(root, w)
        rows, tests = compare(groups, w, daily, attr)
        detail.extend(rows)
        checks.extend(tests)
        audits.append(attr.reset_index().assign(outcome=w))
    t = pd.DataFrame(checks)
    later = t.outcome.eq("test")
    prev = pd.read_csv(folder/"pool_family.csv", float_precision="round_trip")
    assert len(t) == 24 and later.sum() == 16 and len(prev) == 50
    t.loc[later, "holm_16"] = holm(t.loc[later, "p"])
    both = holm(np.r_[prev.p, t.loc[later, "p"]])
    t.loc[later, "holm_66"] = both[50:]
    family = prev[["rule", "kind", "daily_bp", "p"]].copy()
    d = t[later].copy()
    d["rule"] = d.family+"."+d.sort_period+"."+d.contrast
    d["kind"] = "persistence"
    joint = pd.concat([family, d[family.columns]], ignore_index=True)
    assert joint.rule.is_unique
    publish(joint.assign(holm_66=both), folder/"pool_family_66.csv", precision="%.14g")
    publish(t, folder/"leadership_tests.csv", precision="%.14g")
    publish(pd.DataFrame(detail), folder/"leadership.csv", precision="%.14g")
    publish(pd.concat(audits, ignore_index=True), folder/"leadership_costs.csv", precision="%.14g")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", dest="root", type=Path, default=OUT)
    cli.add_argument("--pilot", action="store_true", help="compare development with validation only")
    run(**vars(cli.parse_args()))
