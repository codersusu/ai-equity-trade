"""Synthetic tests for the fixed stock-pool execution comparison."""
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import turnover_io as io
import turnover_probe as probe
import verify_turnover as audit
import turn_cases
import turn_cases_io as extra_io


def trades():
    return pd.DataFrame(dict(rule=["X.sec"]*4, pool=["thin"]*4, date=pd.date_range("2024-01-02", periods=4),
        symbol=["A", "B", "C", "D"], qty=[100, 100, 99, 500], spread=[.8, .8, .8, 4.],
        entry_min=[16]*4, mark=[385]*4, month=["2024-01"]*4,
        outage=[0, 0, 0, 1], contribution=[.01, -.02, .03, -.01], pnl=[30., -60., 90., -30.],
        buy_pct=[1., .5, 1.01, .5], sell_pct=[.5, 1.1, 1.5, np.nan]))


def report(book, center, lag):
    half = ([3., 1., np.nan, np.nan] if center == "NITE" else [5., np.nan, np.nan, 2.])
    t = book.copy()
    t["observed_half"] = half
    t["floor_cost"] = ((t.observed_half/2-1)*t.spread).clip(lower=0).fillna(0.)
    return t.sort_values("symbol", ascending=bool(lag))


class CheckTradingReports(unittest.TestCase):
    def test_missing_and_smaller_spreads_never_create_gains(self):
        with patch.object(probe, "venue_link", report):
            b = trades()
            t = b.merge(probe.penalties(b), on=io.TRIP)
        audit.check_costs(t)
        for tag in ("0", "2"):
            np.testing.assert_allclose(t["fee"+tag], [1.2, 0., 0., 0.])
            np.testing.assert_array_equal(t["coverage"+tag], [2, 1, 0, 1])

    def test_cutoff_and_outage_are_separate(self):
        groups = probe.subsets(trades())
        self.assertEqual(list(groups["at_most1"].symbol), ["A"])
        self.assertEqual(list(groups["over1"].symbol), ["B", "C"])
        self.assertEqual(list(groups["unresolved"].symbol), ["D"])
        self.assertEqual(len(groups["ex5"]), 0)

    def test_only_nyse_and_selected_months_are_added(self):
        with patch.object(io, "orders", return_value=trades()):
            extra = io.additional(None, ["2024-01", "2026-07"])
        self.assertEqual(set(extra), {("2024-01", "N")})
        self.assertEqual(len(extra[("2024-01", "N")][0]), 8)

    def test_share_only_non_nyse_case_archives(self):
        periods = ["2023-05", "2024-04"]
        grid = {m: pd.DataFrame() for m in periods}
        with patch.object(extra_io, "targets_by_month", return_value=grid):
            extra = extra_io.additional(None, periods+["2025-11"])
        self.assertEqual(set(extra), {(m, c) for m in periods for c in "BQD"})

    def test_same_archive_rejects_a_different_zip_with_same_size(self):
        data = pd.DataFrame([dict(file="sample", url="example", month="2025-12",
                                  center="Q", bytes=10, rows=100, sha256="abc")])
        r = next(data.itertuples())
        extra_io.check_same_archive(r, data, data.assign(minutes=2))
        with self.assertRaises(AssertionError):
            extra_io.check_same_archive(r, data, data.assign(sha256="abc2"))

    def test_single_price_is_not_required_for_all_four(self):
        sample = trades().iloc[:1].assign(month="2024-04", gross_bp=5.)
        blank = turn_cases.positions(sample, lambda month: ({}, {}))
        blank["subset"] = "top"
        blank.loc[blank.source.eq("four"), turn_cases.PAY] = 15.
        summary = turn_cases.describe(blank).query("subset == 'top'").set_index("source")
        self.assertTrue(np.isnan(summary.loc["single", "first_usd"]))
        self.assertEqual(summary.loc["single", "unmatched_usd"], 30.)
        self.assertEqual(summary.loc["four", "first_usd"], 15.)


if __name__ == "__main__":
    unittest.main()
