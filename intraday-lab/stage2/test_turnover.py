"""Synthetic tests for the fixed stock-pool execution comparison."""
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import turnover_io as io
import turnover_probe as probe
import verify_turnover as audit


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


if __name__ == "__main__":
    unittest.main()
