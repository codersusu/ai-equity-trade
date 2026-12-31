"""Verify the mapping between the two-day quote studies and four-facility coverage."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from verify_extra import HOME, agree, read

LABELS = ["when", "pool", "signal"]
DAYS = ["20260701", "20260702", "both"]
BANDS = ["small", "missing", "minute", "prompt"]


def verify_sources():
    items = read(HOME/"venue_inputs.csv")
    part = items[items.month.eq("2026-07")].reset_index(drop=True)
    again = read(HOME/"depth_inputs.csv")
    assert len(again) == 7 and set(again.center) == set("NBQD")
    cols = ["file", "url", "month", "center", "bytes", "sha256", "rows"]
    pd.testing.assert_frame_equal(again[cols], part[cols])
    assert again["keys"].nunique() == 1 and again.minutes.sum() > 0
    assert (again.matches >= again.minutes).all() and (again.matches <= again.rows).all()


def percentile(s, q=.5):
    """Use a second implementation for quantiles, retaining empty cells."""
    a = sorted(s.dropna())
    if not a:
        return np.nan
    i, f = divmod((len(a)-1)*q, 1)
    lo = int(i)
    return a[lo] if f == 0 else a[lo]+f*(a[lo+1]-a[lo])


def verify(root):
    if not __debug__:
        raise RuntimeError("Run without -O")
    verify_sources()
    folder = root/"test"
    data = read(folder/"depth_cases.csv.gz")
    display = read(folder/"depth_display.csv").set_index(LABELS+["size_code", "seconds"]).sort_index()
    prices = read(folder/"depth_prices.csv").set_index(LABELS+["size_code", "first_second"]).sort_index()
    quotes = read(folder/"nbbo_events.csv").set_index(LABELS+["seconds"])
    old = read(folder/"taq_quote_trades.csv")
    ref = old[old["sample"].eq("regular") & old.allocation.eq("plan")]
    sip = ref.set_index(["when", "universe", "cohort", "first_second"])
    assert len(display) == 240 and len(prices) == 120 and len(data) == 12320
    assert all(t.index.is_unique for t in (display, prices, quotes, sip))
    assert set(data.seconds) == {0, 1, 5, 15}
    assert set(data.size_code) <= set(BANDS)
    assert data.plan.ge(1).all()
    assert data.quoted.equals(data.total_bp.notna()) and data.both_ok.le(data.quoted).all()
    assert (data.size_code.eq("missing") == ~data.two_prints).all()
    assert data.same_second.le(data.two_prints).all() and data.sip_fast.le(data.sip_pair).all()
    assert data.off_bp.notna().equals(data.quoted & data.two_prints & data.seconds.eq(0))
    assert data.sip_bp.notna().equals(data.quoted & data.sip_pair & data.seconds.eq(0))
    assert not data.duplicated(["day", "symbol", "seconds"]).any()
    fixed = data.groupby(["day", "symbol"])
    assert len(fixed) == 3080 and fixed.size().eq(4).all()
    assert fixed[["size_code", "two_prints", "same_second", "sip_pair", "sip_fast",
                  "plan", "pool", "shock"]].nunique().eq(1).all().all()
    for day in DAYS:
        eligible = data if day == "both" else data[data.day.eq(int(day))]
        for pool in ["original", "thin"]:
            part = eligible[eligible.pool.eq(pool)]
            for label in ["eligible", "shock"]:
                selected = part[part.shock] if label == "shock" else part
                base = (day, pool, label)
                for code in BANDS+["all"]:
                    rows = selected if code == "all" else selected[selected.size_code.eq(code)]
                    for delay in (0, 1, 5, 15):
                        x = rows[rows.seconds.eq(delay)]
                        v = display.loc[base+(code, delay)]
                        same = x[x.both_ok]
                        assert len(x) == v.pairs and x.total_bp.notna().sum() == v.quoted
                        assert len(same) == v.visible and x.age_60.sum() == v.stale
                        assert (same.total_bp <= 8).sum() == v.within8
                        assert (same.total_bp <= 20).sum() == v.within20
                        agree([v.median_cost_bp, v.p90_cost_bp], [percentile(x.total_bp), percentile(x.total_bp, .9)])
                        if code == "all":
                            r = quotes.loc[base+(delay,)]
                            assert v.pairs == r.pairs == r.planned and v.quoted == r.quoted
                            assert v.visible == r.both_ok and v.stale == r.age_60
                            assert v.within8 == r.within_base and v.within20 == r.within_stress
                            agree([v.median_cost_bp, v.p90_cost_bp], [r.total_bp_p50, r.total_bp_p90])
                    marks = rows.loc[rows.seconds.eq(0)]
                    for first in (0, 1):
                        z = prices.loc[base+(code, first)]
                        off = marks.loc[marks.same_second, "off_bp"] if first else marks.off_bp
                        firsts = marks.loc[marks.sip_fast, "sip_bp"] if first else marks.sip_bp
                        paired = pd.concat([off, firsts], axis=1).dropna()
                        assert z.pairs == len(marks)
                        assert z.off_n == off.count() and z.sip_n == firsts.count()
                        assert z.both == len(paired) and z.above8 == (paired.off_bp > 8).sum()
                        assert z.above20 == (paired.off_bp > 20).sum()
                        agree([z.off_bp, z.sip_bp, z.both_off_bp, z.both_sip_bp, z.both_difference_bp],
                              [percentile(off), percentile(firsts), percentile(paired.off_bp),
                               percentile(paired.sip_bp), percentile(paired.off_bp-paired.sip_bp)])
                        if code == "all":
                            r = sip.loc[base+(first,)]
                            assert z.sip_n == r.matched
                            agree(z.sip_bp, r.delta_p50)
    print("Verified 3,080 paired stock-days, 48 NBBO and 24 first-trade controls, 360 summary cells")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
