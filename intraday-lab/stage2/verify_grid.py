"""Verify overlap, all observed failures, and dollar attribution from published files alone."""
import argparse
from pathlib import Path
from collections import Counter

import numpy as np
import pandas as pd

from verify_extra import HOME, agree, read

IDS = ["date", "symbol", "rule"]
OUTCOMES = ("common", "rank", "daily_history", "band", "opening_history", "opening", "relative", "direction")


def queue(frame, pool):
    ok = frame.band.eq("regular")
    if pool == "member":
        ok &= frame.member
    elif pool == "outside":
        ok &= ~frame.member
    elif pool == "union":
        ok = frame.band.isin(["regular", "low"])
    elif pool == "thin":
        ok = frame.band.eq("low")
    else:
        assert pool == "original"
    eligible = frame[ok]
    return set(eligible.index), set(eligible[eligible.groupby("date").position.rank(method="min").le(3)].index)


def verify(root):
    if not __debug__:
        raise RuntimeError("Run without -O")
    base = root/"test"
    flags = read(base/"grid_evidence.csv.gz")
    all_c = read(base/"resolution_candidates.csv.gz")
    all_c = all_c[all_c.window.eq("test")]
    all_o = read(base/"resolution_orders.csv.gz")
    all_o = all_o[all_o.window.eq("test")]
    summary = read(base/"resolution_summary.csv")
    summary = summary[summary.window.eq("test") & summary.scenario.eq("base")]
    detail = read(base/"grid_attribution.csv")
    roll = read(base/"grid_failures.csv")
    ids = ["rule", "pool", "signal", "execution"]
    assert not detail.duplicated(ids+["reason_grid"]).any() and len(detail) == 80*8
    assert len(roll) == 40 and not roll.duplicated(ids[:3]).any()
    assert len(summary) == 80 and not summary.duplicated(ids).any()
    assert flags.notna().all().all() and not flags.duplicated(IDS).any()
    codes = IDS+["member", "cik"]
    pd.testing.assert_frame_equal(flags[codes].sort_values(IDS).reset_index(drop=True),
                                  all_c[codes].drop_duplicates().sort_values(IDS).reset_index(drop=True))
    for k in ("1", "5"):
        for name in ("days", "starts"):
            assert flags[name+k].between(0, 20).all()
        assert flags["days"+k].lt(16).equals(flags["band"+k].eq("unknown"))
        assert flags["starts"+k].lt(16).le(~flags["relative"+k]).all()
        assert flags["relative"+k].le(flags["ready"+k]).all()
        assert flags["opening"+k].le(flags["ready"+k]).all()
        assert flags["direction"+k].le(flags["opening"+k]).all()
        selection = flags["days"+k].ge(16) & flags["direction"+k] & flags["relative"+k]
        assert selection.equals(flags["rank"+k].gt(0))
        got = flags.loc[selection, IDS+["band"+k, "rank"+k, "room"+k]]
        reference = all_c.loc[all_c.signal.eq(int(k)), IDS+["band", "position", "room"]]
        got.columns = reference.columns
        pd.testing.assert_frame_equal(got.set_index(IDS).sort_index(), reference.set_index(IDS).sort_index())
    assert (flags.days5 >= flags.days1).all()
    # Membership and sorting reconstructed from the older candidate ledger.
    ref = all_c.set_index(IDS, drop=False).rename_axis(["d", "s", "r"])
    orders = all_o.set_index(IDS)
    rows = flags.set_index(IDS)
    for (name, pool, source), counts in roll.set_index(ids[:3]).iterrows():
        a = ref[(ref.rule == name) & (ref.signal == source)]
        b = ref[(ref.rule == name) & (ref.signal != source)]
        _, chosen = queue(a, pool)
        eligible, alternate = queue(b, pool)
        assert counts.plans == len(chosen)
        other = str(6-source)
        tally, priority = Counter(), {}
        for key in chosen:
            record = rows.loc[key]
            if key in alternate:
                bad = ["common"]
            elif key in eligible:
                bad = ["rank"]
            else:
                bad = []
                liquid = record["band"+other]
                if liquid == "unknown":
                    bad.append("daily_history")
                elif pool != "union" and (liquid == "low") != (pool == "thin"):
                    bad.append("band")
                enough = record["starts"+other] >= 16
                if not enough:
                    bad.append("opening_history")
                if not record["opening"+other]:
                    bad.append("opening")
                if record["ready"+other] and enough and not record["relative"+other]:
                    bad.append("relative")
                if record["opening"+other] and not record["direction"+other]:
                    bad.append("direction")
            assert bad
            tally.update(bad)
            priority[key] = bad[0]
        for reason in OUTCOMES:
            assert counts[reason] == tally[reason]
        for fill in (1, 5):
            cond = lambda df: df.rule.eq(name) & df.pool.eq(pool) & df.signal.eq(source) & df.execution.eq(fill)
            old = summary[cond(summary)].iloc[0]
            booked = orders[(orders.index.get_level_values("rule") == name) & orders.pool.eq(pool)
                            & orders.signal.eq(source) & orders.execution.eq(fill)]
            assert set(booked.index) == chosen and len(booked) == old.signals == len(chosen)
            # The prior summary used a stationary minute reference,
            # whereas this audit compares both directions.
            assert old.common == (len(chosen) if source == 1 else len(chosen & alternate))
            assert old.comparator == (len(chosen) if source == 1 else len(alternate))
            assert counts["common"] == len(chosen & alternate)
            group = detail[cond(detail)]
            assert set(group.reason_grid) == set(OUTCOMES)
            assert group.trades.sum() == old.trades and group.unresolved.sum() == old.unresolved
            agree(group.net_usd.sum(), old.net_usd)
            reasons = np.array([priority[k] for k in booked.index], dtype=str)
            for record in group.itertuples():
                q = booked[reasons == record.reason_grid]
                assert record.plans == len(q)
                assert record.trades == q.qty.gt(0).sum() and record.unresolved == q.outage.sum()
                agree(record.net_usd, q.pnl.sum())
    print("Verified", len(flags), "union rows, 40 queues, 80 execution groups and 640 outcome cells")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=HOME/"results")
    verify(cli.parse_args().out)
