"""Audit Tokyo signals and exits against TSE half-day trading ranges (§36).

The normal run needs only the price relationships and the published orders.
--build additionally requires the targeted cache of tse_io.py and verifies
these relationships against it. The trade engine never reads these files.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from inputs import HOME
from scoring import OUT, publish
import tse_io as reports

REL = HOME/"tse_relations.csv.gz"
FAMILY = ["source", "window", "rule"]
KEY = FAMILY+["date", "symbol", "rank"]
TRIP = KEY+["scenario"]
CASE = ["base", "joint"]
CHECKS = ["open_bp", "anchor_bp", "gap_kept", "entry_in", "exit_in"]


def read_prices(plans):
    panels = []
    for day, labels in reports.requests(plans).items():
        df = pd.read_csv(reports.FOLDER/(day+".csv"), parse_dates=["date"], float_precision="round_trip")
        assert df.date.eq(pd.Timestamp(day)).all() and df.symbol.tolist() == labels
        panels.append(df)
    data = pd.concat(panels, ignore_index=True)
    assert not data.duplicated(["date", "symbol"]).any()
    return data


def load(root):
    t = reports.plans(root)
    out = []
    for name in ("tokyo", "direct_jp"):
        q = pd.read_csv(root/"test"/f"{name}_orders.csv.gz", parse_dates=["date"],
                        float_precision="round_trip")
        out.append(q.loc[q.scenario.isin(CASE)].assign(source=name))
    s = pd.concat(out, ignore_index=True)
    z = t[KEY+["prior", "gap", "move", "anchor", "reference"]].merge(
        s[TRIP+["filled", "entry", "exit_mark", "entry_price", "exit_price", "unresolved", "pnl"]],
        on=KEY, how="outer", validate="1:m", indicator=True)
    assert len(z) == 1510 and z._merge.eq("both").all() and not z.duplicated(TRIP).any()
    assert z.groupby(KEY).size().eq(2).all()
    return z.drop(columns="_merge").sort_values(TRIP).reset_index(drop=True)


def within(price, clock, table):
    """No entry, no relevant trade range or no time stays unknown."""
    am = clock.fillna("").lt("12:00")
    lo = table.am_l.where(am, table.pm_l)
    hi = table.am_h.where(am, table.pm_h)
    seen = price.notna() & lo.notna() & hi.notna() & clock.notna()
    return price.between(lo-1.e-7, hi+1.e-7).astype(float).where(seen)


def gap_kept(rule, value):
    high, low = rule.str.startswith("N.up."), rule.str.startswith("N.down.")
    ok = ((high & value.between(.02-1.e-12, .20+1.e-12))
          | (low & value.between(-.20-1.e-12, -.02+1.e-12)))
    return ok.astype(float).where((high | low) & value.notna())


def relations(grid, daily):
    x = grid.merge(daily, on=["date", "symbol"], how="left", validate="m:1")
    prev = daily[["date", "symbol", "pm_c", "page"]].rename(
        columns={"date": "prior", "pm_c": "prior_close", "page": "prior_page"})
    x = x.merge(prev, on=["prior", "symbol"], how="left", validate="m:1")
    assert x.page.notna().all() and x.prior_page.notna().all()
    am = x.window.isin(["morning", "delayed"])
    today = x.am_o.where(am, x.pm_o)
    anchor = x.prior_close.where(am, x.am_c)
    out = x[TRIP+["page", "prior_page"]].copy()
    out["open_bp"] = (x.reference/(1.+x.move)/today-1.)*10000
    out["anchor_bp"] = (x.anchor/anchor-1.)*10000
    out["gap_kept"] = gap_kept(x.rule, today/anchor-1)
    out["entry_in"] = within(x.entry_price, x.entry, x)
    out["exit_in"] = within(x.exit_price, x.exit_mark, x)
    # Tiny conversions of decimal JPY amounts through return ratios are noise.
    for field in ("open_bp", "anchor_bp"):
        out[field] = out[field].round(7)+0.
    return out


def case_study(daily):
    """Standard limit in the 1,500 to below 2,000 JPY reference band.

    This arithmetic does not assert that a normal limit applied (exceptions
    are possible), that a specific minute traded, or that a sell was filled.
    """
    s = daily[daily.symbol.eq("3905.T")].set_index("date")
    a = s.loc["2026-10-23"]
    b = s.loc["2026-10-26"]
    assert a.page == b.page == 133
    assert a.pm_c == 1530. and b.pm_c == b.pm_h == 1930.
    assert 1500 <= a.pm_c < 2000 and b.pm_c-a.pm_c == 400
    print("3905.T report pages and usual limit arithmetic confirmed")


def extract(root):
    data = load(root)
    raw = read_prices(data)
    case_study(raw)
    r = relations(data, raw)
    publish(r, reports.FOLDER/REL.name, precision="%.15g")
    if REL.exists():
        pd.testing.assert_frame_equal(reload(REL), reload(reports.FOLDER/REL.name), check_exact=True)


def reload(path):
    return pd.read_csv(path, parse_dates=["date"], float_precision="round_trip")


def summarize(x):
    out = []
    for key, g in x.groupby(FAMILY+["scenario"], sort=True):
        e = g[g.filled.gt(0)]
        missing = e[e.unresolved.eq(1)]
        known = e[e.unresolved.eq(0)]
        daily = known.groupby("date").pnl.sum()
        removed = daily.nlargest(1).sum()
        out.append(dict(zip(FAMILY+["scenario"], key), plans=len(g), trades=len(e),
                        pages=g.page.gt(0).sum(), prior_pages=g.prior_page.gt(0).sum(),
                        open_known=g.open_bp.notna().sum(),
                        open_10bp=g.open_bp.abs().gt(10).sum(),
                        anchor_known=g.anchor_bp.notna().sum(),
                        anchor_10bp=g.anchor_bp.abs().gt(10).sum(),
                        gaps=g.gap_kept.notna().sum(), gap_lost=g.gap_kept.eq(0).sum(),
                        entry_seen=e.entry_in.notna().sum(), entry_out=e.entry_in.eq(0).sum(),
                        exit_seen=known.exit_in.notna().sum(), exit_out=known.exit_in.eq(0).sum(),
                        unresolved=len(missing), mark_seen=missing.exit_in.notna().sum(),
                        mark_out=missing.exit_in.eq(0).sum(), pnl=e.pnl.sum(),
                        marked_yen=missing.pnl.sum(), confirmed_yen=known.pnl.sum(),
                        best_day_yen=removed, ex_day_yen=known.pnl.sum()-removed))
    return pd.DataFrame(out)


def run(root=OUT, build=False):
    reports.run(root)
    if build:
        extract(root)
        print("Verified analytical observations against the local TSE extraction")
        return
    facts = reload(REL)
    combined = load(root).merge(facts, on=TRIP, how="outer", indicator=True, validate="1:1")
    assert combined._merge.eq("both").all() and len(combined) == 1510
    assert combined.loc[combined.filled.eq(0), ["entry_in", "exit_in"]].isna().all().all()
    for col in ("gap_kept", "entry_in", "exit_in"):
        assert combined[col].dropna().isin([0, 1]).all()
    summary = summarize(combined)
    missing = combined[combined.unresolved.eq(1)]
    subset = TRIP+["page", "entry", "exit_mark", "filled", "entry_in", "exit_in", "pnl"]
    publish(summary, root/"test/tse_summary.csv", precision="%.14g")
    publish(missing[subset], root/"test/tse_marks.csv", precision="%.14g")
    print("TSE checks on", len(combined)//2, "orders and", len(missing), "unconfirmed exits")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT, dest="root")
    cli.add_argument("--build", action="store_true")
    run(**vars(cli.parse_args()))
