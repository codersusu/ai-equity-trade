"""Sensitivity of the original EPS rule to four-place decimal precision.

The SEC data dictionary limits NUM.value to four decimal places. Allow
absolute error <= 1e-4 per EPS (conservative for rounding or truncation).
The result only bounds the numeric effect on membership, conditional on
the same concepts, dates, period definitions, identities and price inputs.
It cannot cover mis-tagging, omissions, splits or delays.
"""
from collections import defaultdict

import numpy as np
import pandas as pd

from issuers import DAYS, ORD, eps_history, next_trade, reports_from_files
from ledger import CAL, WINDOWS
from scoring import publish
from stats import compounds

ERROR = 1e-4
SMALL = 1e-10


def band(change, scale):
    # For n >= 6 consecutive differences, the sample standard deviation
    # equals ||P d||_2 / sqrt(n-1) for the mean-centering projection P.
    # Projection cannot increase the Euclidean norm. The max perturbation
    # of each difference is 2*ERROR. sqrt(6/5) dominates sqrt(n/(n-1)).
    radius = 2*ERROR*np.sqrt(6/5)
    upper_scale = scale+radius
    lower_scale = np.maximum(0., scale-radius)
    lo = np.where(lower_scale > SMALL, (change-2*ERROR)/upper_scale, -np.inf)
    hi = np.maximum(0., change+2*ERROR)/np.maximum(SMALL, lower_scale)
    # Only the test against a positive threshold matters. A negative lower
    # endpoint never qualifies, even if a more negative ratio is possible.
    return np.where(lo >= 1., lo, -np.inf), hi


def bounded_reports(src, end):
    q = eps_history(reports_from_files(end))
    rows = next_trade(q[q.scale.notna()].copy())
    rows = rows[(DAYS[rows.i] >= "2015-01-01") & (DAYS[rows.i] <= end) & CAL.full[rows.i]].copy()
    rows["lo"], rows["hi"] = band(rows.change.to_numpy(), rows.scale.to_numpy())
    rows["passes"] = rows.score.ge(1.) & np.isfinite(rows.score)
    rows["guaranteed"] = rows.lo.ge(1.)
    rows["possible"] = rows.hi.ge(1.)
    assert (rows.guaranteed <= rows.passes).all() and (rows.passes <= rows.possible).all()
    rows["symbol"], rows["sic"] = src.identity.symbols_for(rows.cik.to_numpy(), ORD[rows.i])
    rows["mapped"] = rows.symbol.ne("") & rows.sic.gt(0)
    return rows


def day_bound(frame):
    # Several quarters might be filed together. Aggregate both bounds
    # per security because only the maximum is used in the original rule.
    g = frame.groupby("symbol", sort=False).agg(
        lo=("lo", "max"), hi=("hi", "max"), score=("score", "max")).reset_index()
    g = g.sort_values(["score", "symbol"], ascending=[False, True])
    chosen = g[g.score.ge(1.)].head(3)
    other = g[~g.symbol.isin(chosen.symbol)]
    threshold_loss = chosen.lo.lt(1.).any()
    barrier = 1. if len(chosen) < 3 else max(1., chosen.lo.min())
    outsider = other.hi.ge(barrier).any()
    return tuple(chosen.symbol), dict(pool=len(g), qualified=int(g.score.ge(1).sum()),
            near_threshold=int((g.lo.lt(1.) & g.hi.ge(1.)).sum()), selected=len(chosen),
            possible_loss=int(threshold_loss), possible_entry=int(outsider),
            uncertain=int(threshold_loss or outsider))


class Precision:
    def __init__(self, src, main, end=WINDOWS["test"][1]):
        self.all = bounded_reports(src, end)
        self.ready = self.all[self.all.mapped & self.all.possible].copy()
        self.expected = defaultdict(list)
        for o in main["N.eps"]:
            self.expected[o.plan.day].append(o.plan.symbol)
        self.checks = []

    def step(self, panel):
        rows = self.ready[self.ready.i.isin(panel.stats.i)]
        x = panel.info.loc[panel.info.sec, ["i", "symbol", "known"]]
        feasible = rows.merge(x, on=["i", "symbol"], how="inner", validate="m:1")
        assert feasible.cik.eq(feasible.known).all()
        for i, g in feasible.groupby("i"):
            names, result = day_bound(g)
            if set(names) != set(self.expected.pop(i, [])):
                raise ValueError(f"{DAYS[i]} EPS selections differ")
            self.checks.append(dict(date=DAYS[i], **result))

    def finish(self, root, loader, periods):
        assert not self.expected
        detail = pd.DataFrame(self.checks).set_index("date").sort_index()
        assert detail.index.is_unique
        results = []
        for w in periods:
            net = loader(root, w)["N.eps"]
            events = self.all[DAYS[self.all.i].isin(net.index)]
            keep = detail.reindex(net.index, fill_value=0)
            changed = keep.uncertain.eq(1)
            results.append(dict(window=w, computed=len(events), positive=int(events.passes.sum()),
                uncertain_positive=int((events.possible & ~events.guaranteed).sum()),
                mapped_uncertain=int((events.possible & ~events.guaranteed & events.mapped).sum()),
                after_screens_uncertain=int(keep.near_threshold.sum()),
                trades_planned=int(keep.selected.sum()), active_decisions=int(keep.selected.gt(0).sum()),
                uncertified_days=int(changed.sum()), uncertified_plans=int(keep.loc[changed, "selected"].sum()),
                retained_pct=100*compounds(net[~changed]), original_pct=100*compounds(net)))
        publish(pd.DataFrame(results), root/"test"/"eps_precision.csv")
        publish(detail.reset_index(), root/"test"/"eps_threshold.csv")
