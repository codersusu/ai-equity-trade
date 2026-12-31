"""Repeat the price and quantity check around ten preselected order dates.

The case selection was made on dollars from the original simulations.
Do not infer a population fill rate from these months, prices or sizes.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from holdout_tape import details, ALTERNATIVES
from inputs import sha
from scoring import OUT, publish
import turnover_io as alt
import turn_cases_io as src
from venue_check import KEYS, assemble, lookup
from venue_data import locations

PAY = [k+"_usd" for k in ALTERNATIVES]
SHARED = ["entry_lag", "exit_lag", "enough12", "enough60", "gross_delta_bp"]+PAY
BINS = ("top", "bottom", "other")


def sources(month):
    frames = []
    for pin, folder in [(alt.PIN, alt.FOLDER), (src.PIN, src.FOLDER)]:
        manifest = alt.read(pin)
        for r in manifest[manifest.month.eq(month)].itertuples():
            fname, meta = locations(r.file, folder)
            pd.testing.assert_frame_equal(alt.read(meta), manifest[manifest.file.eq(r.file)].reset_index(drop=True))
            assert sha(fname) == r.panel_sha256
            t = pd.read_parquet(fname)
            assert len(t) == r.minutes and not t.duplicated(KEYS).any()
            assert not len(t) or t.date.dt.strftime("%Y-%m").eq(month).all()
            frames.append(t.assign(center=r.center))
    assert len(frames) == 7
    return lookup(assemble(frames[:1])), lookup(assemble(frames))


def check(frame, other, keys, fields):
    ours = frame.set_index(keys, verify_integrity=True).sort_index()
    theirs = other.set_index(keys, verify_integrity=True).sort_index()
    pd.testing.assert_index_equal(ours.index, theirs.index)
    np.testing.assert_allclose(ours[fields], theirs[fields], atol=1e-5, rtol=2e-8, equal_nan=True)


def corroborate(root, single, joint):
    def archived(name):
        x = alt.read(root/"test"/name)
        x = x[x.date.str[:7].isin(src.MONTHS)].copy()
        x["date"] = pd.to_datetime(x.date)
        return x
    old = archived("turnover_trades.csv.gz")
    check(single, old, alt.TRIP, ["qty", "pnl"]+SHARED)
    ref = archived("four_trips.csv.gz")
    original = joint[joint.pool.eq("original")]
    core = ref[ref.rule.isin(alt.RULES)]
    check(original, core, ["rule", "date", "symbol"], ["qty", "entry_venues", "exit_venues"]+SHARED)
    print("Matched", len(old), "single-facility and", len(core), "four-facility control observations")


def positions(book, marks):
    rows = []
    for m in src.MONTHS:
        single, joint = marks(m)
        for r in book[book.month.eq(m)].itertuples():
            fields = {k: getattr(r, k) for k in alt.TRIP+["qty", "pnl"]}
            for tag, data in [("single", single), ("four", joint)]:
                rows.append(dict(source=tag, **fields, **details(r, data)))
    out = pd.DataFrame(rows)
    assert len(out) == 2*book.month.isin(src.MONTHS).sum()
    return out


def describe(frame):
    rows = []
    for tag in ("single", "four"):
        for subset in BINS:
            k = frame[frame.source.eq(tag) & frame.subset.eq(subset)]
            p = k[k.first_usd.notna()]
            a = dict(source=tag, subset=subset, orders=len(k), pairs=len(p), original_usd=k.pnl.sum(),
                     matched_usd=p.pnl.sum(min_count=1), unmatched_usd=k[k.first_usd.isna()].pnl.sum(),
                     qty12=p.enough12.sum(), qty60=p.enough60.sum())
            a.update({key: p[key].sum(min_count=1) for key in PAY})
            rows.append(a)
    return pd.DataFrame(rows)


def run(root=OUT):
    book = alt.orders(root)
    rows = positions(book, sources)
    corroborate(root, rows[rows.source.eq("single")], rows[rows.source.eq("four")])
    sample = rows[rows.rule.eq("X.sec") & rows.pool.eq("thin")].copy()
    cases = alt.read(root/"test/episode_cases.csv")
    cases["date"] = pd.to_datetime(cases.date)
    cases["subset"] = np.where(cases.pnl.gt(0), "top", "bottom")
    assert len(cases) == 10 and cases.subset.eq("top").sum() == 5
    k = ["date", "symbol"]
    sample = sample.merge(cases[k+["subset"]], how="left", on=k, validate="m:1")
    assert sample.subset.notna().sum() == 20
    sample["subset"] = sample.subset.fillna("other")
    sample = sample.sort_values(k+["source"]).reset_index(drop=True)
    publish(sample, root/"test/case_prints.csv", precision="%.14g")
    publish(describe(sample), root/"test/case_print_summary.csv", precision="%.14g")
    print("Checked", len(sample)//2, "positions including ten extreme trades")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
