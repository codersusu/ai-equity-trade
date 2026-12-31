"""Measure where reported short-sale size and the NBBO agree, without inferring fills.

No portfolio is formed. Both legs are assessed against the same intended
shares. Off-exchange volume is known only after the quotation snapshot.
The full July SIP tape and the public FINRA files remain outside git.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

import depth_io as source
import nbbo_events as events
import taq_check as sip
import venue_data as tape
from holdout_tape import month
from nbbo_io import DAYS, DELAYS
from scoring import OUT, publish

BUCKETS = ("all", "missing", "small", "minute", "prompt")
KEY = ["day", "symbol"]
LABEL = KEY+["pool", "shock", "plan"]


def bucket(a, b, q):
    if a is None or b is None:
        return "missing"
    if min(a.volume, b.volume) < q:
        return "small"
    if min(a.volume12, b.volume12) < q:
        return "minute"
    return "prompt"


def reference():
    current = pd.read_csv(source.PIN)
    earlier = pd.read_csv(tape.PIN)
    old = earlier[earlier.month.eq(source.MONTH)].reset_index(drop=True)
    pd.testing.assert_frame_equal(current[source.HEAD], old[source.HEAD])
    baseline = month(old, tape.FOLDER, source.MONTH)
    captured = month(current, source.FOLDER, source.MONTH)
    for k in sorted(source.legacy()):
        for a, b in zip(baseline, captured, strict=True):
            assert a.get(k) == b.get(k)
    print("Both one- and four-facility lookups agree across", len(source.legacy()), "legacy keys")
    return captured[1]


def clocks(tags, combined):
    """Separate the quote-delay measurements and the two trade references."""
    positions = pd.concat([events.snapshots(tags, d) for d in DAYS], ignore_index=True)
    assert not positions.duplicated(KEY+["seconds"]).any()
    assert len(positions) == len(tags)*len(DELAYS)
    q, _, _ = sip.quotes(sorted(tags.symbol.unique()))
    t = sip.prints()["regular"]
    orders = tags[LABEL].reset_index(drop=True).copy()
    assert orders.plan.ge(1).all()
    pairs = []
    for row in orders.itertuples():
        k = (pd.Timestamp(row.day), row.symbol)
        a, b = combined.get((*k, 16)), combined.get((*k, 385))
        both = a is not None and b is not None
        pairs.append(dict(size_code=bucket(a, b, row.plan), two_prints=both,
                          same_second=both and a.wait == 0 and b.wait == 0,
                          start=a.first if a else np.nan, end=b.first if b else np.nan))
    data = pd.DataFrame(pairs)
    # Replicate the SIP calculation independently here, retaining the
    # specific intersection of the two sources rather than comparing medians
    # across different populations.
    def take(frame, stamp):
        ids = pd.MultiIndex.from_frame(orders[KEY].assign(hhmm=stamp))
        return frame.reindex(ids).reset_index(drop=True)
    u, v = take(q, 946), take(q, 1555)
    early, late = take(t, 946), take(t, 1555)
    valid = u.mid.notna() & v.mid.notna()
    seen = early.price.gt(0) & late.price.gt(0)
    data["sip_pair"] = seen
    data["sip_fast"] = seen & early.wait_s.lt(1.) & late.wait_s.lt(1.)
    def distance(buy, sell):
        return ((u.ask/buy-1)+(1-v.bid/sell))*1e4
    data["sip_bp"] = distance(early.price, late.price).where(valid & seen)
    data["off_bp"] = distance(data.start, data.end).where(valid & data.two_prints)
    marks = pd.concat([orders, data.drop(columns=["start", "end"])], axis=1)
    result = positions[KEY+["seconds", "quoted", "both_ok", "total_bp", "age_60"]].merge(
        marks, on=KEY, how="left", validate="m:1")
    assert result.plan.notna().all()
    assert result.loc[result.seconds.eq(0), "off_bp"].notna().equals(
        (result.quoted & result.two_prints)[result.seconds.eq(0)])
    # The print deltas always concern the instantaneous quotes.
    keep = result.seconds.eq(0)
    result.loc[~keep, ["off_bp", "sip_bp"]] = np.nan
    return result.sort_values(["day", "symbol", "seconds"]).reset_index(drop=True)


def quantile(v, q=.5):
    x = v.dropna().to_numpy()
    return np.quantile(x, q) if len(x) else np.nan


def status(x):
    return dict(pairs=len(x), quoted=int(x.quoted.sum()), visible=int(x.both_ok.sum()),
                within8=int((x.both_ok & x.total_bp.le(8)).sum()),
                within20=int((x.both_ok & x.total_bp.le(20)).sum()), stale=int(x.age_60.sum()),
                median_cost_bp=quantile(x.total_bp), p90_cost_bp=quantile(x.total_bp, .9))


def compare(x, fast):
    a = x.off_bp.notna()
    b = x.sip_bp.notna()
    if fast:
        a &= x.same_second
        b &= x.sip_fast
    selected = x[a & b]
    return dict(pairs=len(x), off_n=int(a.sum()), sip_n=int(b.sum()), both=len(selected),
                off_bp=quantile(x.loc[a, "off_bp"]), sip_bp=quantile(x.loc[b, "sip_bp"]),
                both_off_bp=quantile(selected.off_bp), both_sip_bp=quantile(selected.sip_bp),
                both_difference_bp=quantile(selected.off_bp-selected.sip_bp),
                above8=int(selected.off_bp.gt(8).sum()), above20=int(selected.off_bp.gt(20).sum()))


def summarize(x):
    depth, price = [], []
    for day in [*DAYS, "both"]:
        groups = x if day == "both" else x[x.day.eq(day)]
        for pool in ("original", "thin"):
            q = groups[groups.pool.eq(pool)]
            for name in ("eligible", "shock"):
                q1 = q if name == "eligible" else q[q.shock]
                for code in BUCKETS:
                    chosen = q1 if code == "all" else q1[q1.size_code.eq(code)]
                    label = dict(when=day, pool=pool, signal=name, size_code=code)
                    for delay in DELAYS:
                        depth.append(dict(**label, seconds=delay, **status(chosen[chosen.seconds.eq(delay)])))
                    for fast in (0, 1):
                        price.append(dict(**label, first_second=fast,
                                          **compare(chosen[chosen.seconds.eq(0)], fast)))
    return pd.DataFrame(depth), pd.DataFrame(price)


def run(root=OUT):
    combined = reference()
    data = clocks(events.states(), combined)
    depth, price = summarize(data)
    for label, frame in [("cases.csv.gz", data), ("display.csv", depth), ("prices.csv", price)]:
        publish(frame, root/"test"/("depth_"+label), precision="%.16g")
    print("Checked", len(data)//4, "stock days and", len(depth)+len(price), "aggregations")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=OUT)
    run(cli.parse_args().out)
