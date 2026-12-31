"""Verify the re-ranked trade, report-coverage and fee tables offline."""
import argparse
import hashlib
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

HOME = Path(__file__).resolve().parent
RULES = ["N.up", "N.down", "N.break", "X.sec"]
POOLS = ["original", "member", "outside", "thin", "union"]
TRIP = ["rule", "pool", "date", "symbol"]
USD = ["first_usd", "last_usd", "late_entry_usd", "late_exit_usd", "stress_usd"]


def read(path):
    return pd.read_csv(path, keep_default_na=False, na_values=[""], low_memory=False,
                       float_precision="round_trip")


def agree(x, y):
    np.testing.assert_allclose(x, y, atol=1e-5, rtol=2e-8, equal_nan=True)


def check_months(t):
    x = read(HOME/"turnover_inputs.csv")
    raw = read(HOME/"print_inputs.csv")
    pd.testing.assert_frame_equal(x[raw.columns], raw)
    assert len(x) == 39 and x.center.eq("N").all() and x.month.is_unique
    for m in x.itertuples():
        g = t[t.date.str[:7].eq(m.month)]
        cells = set()
        for r in g.itertuples():
            stop = r.exit_plan if r.outage else r.exit_min
            for point in (r.entry_min, stop):
                h, mi = divmod(int(point)+570, 60)
                cells.add((r.date, r.symbol, f"{h:02}:{mi:02}"))
        ids = [f"{s}|{d.replace('-', '')}|{minute}" for d, s, minute in sorted(cells)]
        assert len(ids) >= m.minutes > 0
        assert hashlib.sha256("\n".join(ids).encode()).hexdigest() == m.keys


def check_costs(t):
    for lag in ("0", "2"):
        totals = []
        masks = []
        for center in ("c", "n"):
            tag = center+lag
            half = t["half_"+tag]
            masks.append(half.notna().astype(int))
            assert half[t.qty.lt(100) | t.qty.ge(10000)].isna().all()
            # Mean effective half-width in bp. Gross notional on both
            # legs equals baseline spread dollars / 2bp on stock orders.
            fee = ((half/2-1)*t.spread).clip(lower=0).fillna(0.)
            agree(t["extra_"+tag], fee)
            totals.append(fee)
        agree(t["coverage"+lag], sum(masks))
        agree(t["fee"+lag], np.maximum(*totals))


def check_marks(t, folder):
    valid = t.entry_lag.notna() & t.exit_lag.notna()
    for v in USD+["gross_delta_bp"]:
        assert valid.equals(t[v].notna())
    for v in ("entry_lag", "exit_lag"):
        assert t[v].dropna().isin(range(60)).all()
    assert (t.enough12.le(t.enough60) & t.enough60.le(valid.astype(int))).all()
    assert t.loc[valid, "first_usd"].gt(t.loc[valid, "stress_usd"]).all()
    stamps = ["date", "symbol", "entry_min", "exit_plan", "exit_min"]
    grouped = t.sort_values("qty").groupby(stamps)
    assert grouped[["entry_lag", "exit_lag"]].nunique(dropna=False).max().max() <= 1
    assert (grouped[["enough12", "enough60"]].diff().fillna(0.) <= 0).all().all()
    audit = read(folder/"trf_same.csv.gz")
    order = ["rule", "date", "symbol"]
    a = audit[audit.rule.isin(RULES)].set_index(order, verify_integrity=True).sort_index()
    b = t[t.pool.eq("original") & t.outage.eq(0)].set_index(order, verify_integrity=True).sort_index()
    pd.testing.assert_index_equal(a.index, b.index)
    common = ["qty", "entry_lag", "exit_lag", "gross_delta_bp", "enough12", "enough60"]
    agree(a[common+["replaces_usd"]], b[common+["first_usd"]])


def check_summary(data, summary, floor):
    assert len(summary) == 20*6
    totals = summary.set_index(["rule", "pool", "subset"], verify_integrity=True)
    for rule, pool in product(RULES, POOLS):
        t = data[data.rule.eq(rule) & data.pool.eq(pool)]
        dated = sorted(t.groupby("date").contribution.sum().items(), key=lambda p: (-p[1], p[0]))
        ok = t.outage.eq(0)
        high = t.buy_pct.gt(1) | t.sell_pct.gt(1)
        five = t.date.isin([d for d, value in dated[:5]])
        masks = dict(complete=ok, unresolved=~ok, best5=ok & five, ex5=ok & ~five,
                     over1=ok & high, at_most1=ok & ~high)
        for subset, mask in masks.items():
            r = totals.loc[rule, pool, subset]
            sub = t[mask]
            p = sub[sub.gross_delta_bp.notna()]
            missed = sub[sub.gross_delta_bp.isna()]
            assert len(sub) == r.trades and sub.date.nunique() == r.dates and len(p) == r.pairs
            assert p.enough12.sum() == r.qty12 and p.enough60.sum() == r.qty60
            agree([r.original_usd, r.matched_usd, r.unmatched_usd],
                  [sub.pnl.sum(), p.pnl.sum(min_count=1), missed.pnl.sum()])
            agree(r[USD].to_numpy(dtype=float), p[USD].sum(min_count=1))
            agree(r.abs_median_bp, p.gross_delta_bp.abs().quantile(.5))
            for lag in ("0", "2"):
                fee, coverage = "fee"+lag, "coverage"+lag
                assert r["both"+lag] == sub[coverage].eq(2).sum()
                assert r["either"+lag] == sub[coverage].gt(0).sum()
                assert r["paired_known"+lag] == p[coverage].gt(0).sum()
                agree([r["cost"+lag], r["fixed"+lag], r["first_less_fee"+lag]],
                      [sub[fee].sum(), (sub.pnl-sub[fee]).sum(),
                       p.first_usd.sum(min_count=1)-p[fee].sum()])
        if pool == "original":
            for lag in ["0", "2"]:
                s = floor.loc[rule, int(lag)]
                assert s.orders == len(t) and s.both == t["coverage"+lag].eq(2).sum()
                assert s.either == t["coverage"+lag].gt(0).sum()
                agree(s.additional_usd, t["fee"+lag].sum())


def check_cases(data, dest):
    """Reconstruct the dated tail selection before looking at replacement marks."""
    x = data[data.rule.eq("X.sec") & data.pool.eq("thin")].copy()
    assert x.outage.eq(0).all()
    x["subset"] = "other"
    x.loc[x.nlargest(5, "pnl").index, "subset"] = "top"
    x.loc[x.nsmallest(5, "pnl").index, "subset"] = "bottom"
    months = set(x.loc[x.subset.ne("other"), "date"].str[:7])
    assert months == {"2023-05", "2023-06", "2023-07", "2023-08", "2024-04", "2025-12"}
    x = x[x.date.str[:7].isin(months)].set_index(TRIP, verify_integrity=True).sort_index()
    inputs = read(HOME/"turn_cases_inputs.csv").set_index("file", verify_integrity=True).sort_index()
    main = read(HOME/"holdout_inputs.csv")
    main = main[main.month.isin(months) & main.center.ne("N")].set_index("file", verify_integrity=True).sort_index()
    fields = ["url", "month", "center", "bytes", "sha256", "rows"]
    pd.testing.assert_frame_equal(inputs[fields], main[fields])
    keys = read(HOME/"turnover_inputs.csv").set_index("month")["keys"]
    assert len(inputs) == 36 and inputs["keys"].equals(inputs.month.map(keys))
    cases = read(dest/"case_prints.csv")
    assert set(cases.source) == {"single", "four"} and len(cases) == 2*len(x)
    stats = read(dest/"case_print_summary.csv").set_index(["source", "subset"], verify_integrity=True)
    assert len(stats) == 6 and len(x) >= 10
    fields = ["entry_lag", "exit_lag", "enough12", "enough60", "gross_delta_bp"]+USD
    for tag in ("single", "four"):
        t = cases[cases.source.eq(tag)].set_index(TRIP, verify_integrity=True).sort_index()
        pd.testing.assert_index_equal(x.index, t.index)
        assert x.subset.equals(t.subset)
        agree(x[["qty", "pnl"]], t[["qty", "pnl"]])
        if tag == "single":
            agree(x[fields], t[fields])
        ok = t.entry_lag.notna() & t.exit_lag.notna()
        for col in ["gross_delta_bp"]+USD:
            assert ok.equals(t[col].notna())
        assert (t.enough12.le(t.enough60) & t.enough60.le(ok.astype(int))).all()
        for side in ("entry", "exit"):
            field = side+"_lag"
            assert t[field].dropna().isin(range(60)).all()
            assert t[field].notna().equals(t[side+"_venues"].gt(0))
            assert t[field].fillna(60).le(x[field].fillna(60)).all()
        assert t.enough12.ge(x.enough12).all() and t.enough60.ge(x.enough60).all()
        assert t.loc[ok, "first_usd"].gt(t.loc[ok, "stress_usd"]).all()
        for label in ("top", "bottom", "other"):
            z = t[t.subset.eq(label)]
            filled = z[z.first_usd.notna()]
            a = stats.loc[tag, label]
            assert a.orders == len(z) and a.pairs == len(filled)
            assert a.qty12 == filled.enough12.sum() and a.qty60 == filled.enough60.sum()
            agree([a.original_usd, a.matched_usd, a.unmatched_usd],
                  [z.pnl.sum(), filled.pnl.sum(min_count=1), z[z.first_usd.isna()].pnl.sum()])
            agree(a[USD], filled[USD].sum(min_count=1))
    print("Verified", len(x), "case-month orders, 36 extra panels and 6 case subsets")


def run(root=HOME/"results"):
    dest = root/"test"
    core = read(dest/"test/trades.csv.gz").assign(pool="original")
    rerank = read(dest/"rerank_trades.csv.gz")
    original = pd.concat([core, rerank], ignore_index=True)
    keys = original.window.eq("test") & original.rule.isin(RULES)
    t = original.loc[keys].set_index(TRIP, verify_integrity=True).sort_index()
    a = read(dest/"turnover_trades.csv.gz").set_index(TRIP, verify_integrity=True).sort_index()
    pd.testing.assert_index_equal(t.index, a.index)
    common = ["qty", "outage", "pnl"]
    agree(t[common], a[common])
    data = t.join(a.drop(columns=common), how="left", validate="1:1").reset_index()
    check_months(data)
    check_costs(data)
    check_marks(data, dest)
    floor = read(dest/"spread_floor.csv").set_index(["rule", "months_lag"], verify_integrity=True)
    check_summary(data, read(dest/"turnover_summary.csv"), floor)
    if (HOME/"turn_cases_inputs.csv").exists() or (dest/"case_prints.csv").exists():
        check_cases(data, dest)
    print("Verified", len(data), "orders, 39 single-facility months, two execution reports and 120 subsets")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    run(cli.parse_args().out)
