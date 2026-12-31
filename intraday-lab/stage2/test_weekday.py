"""Synthetic tests of timing controls and crossed sampling."""
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import same_asset as own


class WithinSecurityTests(unittest.TestCase):
    def test_exact_week_lag_skips_short_and_closed_sessions(self):
        # The previous Thursday was Thanksgiving and the previous Friday closed early.
        days = pd.to_datetime(["2024-12-05", "2024-12-06"])
        dates = own.target_dates(pd.DataFrame(dict(date=days)))
        self.assertEqual(len(dates), 8)
        self.assertFalse(dates.lag.eq(1).any())
        self.assertEqual(set(dates.lag), {0, 2, 3, 4})
        delta = (dates.date-own.DAYS[dates.i]).dt.days
        self.assertTrue(delta.eq(7*dates.lag).all())

    def test_two_references_and_both_prints_required(self):
        trades = pd.DataFrame(dict(
            window="test", date=pd.Timestamp("2023-08-03"), trade=[1, 2, 3], rule="N.up",
            cik=1, symbol=["A", "B", "C"], pnl=2., weight=.1, gross_bp=20., net_bp=10.,
            entry_min=16, entry_plan=16, exit_min=[385, 385, 386], exit_plan=385, outage=0))
        data = pd.DataFrame(dict(trade=[1, 1, 1, 2, 2, 3, 3], lag=[0, 2, 4, 0, 3, 2, 3],
                                 asset=[20, 2, 4, 20, 8, 2, 4], market=[10, 4, 6, 20, 3, 2, 3]))
        report = own.controls(trades, data)
        self.assertEqual(report.matched.to_list(), [True, False, False])
        self.assertTrue(report.prior_bp.iloc[1:].isna().all())
        self.assertEqual(report.prior_mask.to_list(), [10, 4, 6])
        self.assertAlmostEqual(report.timing_bp.iat[0], 7.)
        self.assertAlmostEqual(report.adjusted_bp.iat[0], 2.)

    def test_same_issuer_drawn_as_one_unit(self):
        days = pd.date_range("2024-01-03", periods=30)
        frame = pd.DataFrame(dict(date=days, adjusted_bp=8., weight=.5, cik=100))
        with patch.object(own, "DRAWS", 400):
            np.testing.assert_allclose(own.bands(frame, days, True), [4., 4., 4., 4.])
            frame.loc[10:, "cik"] = 101
            a, b, low, high = own.bands(frame, days, True)
            self.assertEqual((a, b), (4., 4.))
            self.assertLess(low, 4.)
            self.assertGreater(high, 4.)
