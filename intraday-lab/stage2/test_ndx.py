"""Synthetic tests for the annual transfer and constituent changes."""
import unittest

import numpy as np
import pandas as pd

from ndx import FULL, clocks, prior_liquidity, schedule, cohorts
from ndx_io import five_minutes
from ndx_notices import terms
import ndx_control as control


class Transfer(unittest.TestCase):
    def test_missing_prices_and_same_three_mondays(self):
        x = pd.DataFrame(dict(date=[pd.Timestamp("2019-12-23")]*4,
             symbol=list("ABCD"), issuer=list("ABCD"), side=["drop", "drop", "add", "add"],
             eligible=[1, 0, 1, 1], gross_bp=[15., np.nan, 2., 4.],
             prior7_bp=[10., 4., 1., 12.], prior14_bp=[5., 3., 1., np.nan]))
        y = control.analyze(x)
        self.assertAlmostEqual(y["security_bp"], 12)
        self.assertAlmostEqual(y["missing_tilt_bp"], 9)
        self.assertAlmostEqual(y["common_bp"], 13)
        self.assertAlmostEqual(y["net7_bp"], 4)
        self.assertAlmostEqual(y["net14_bp"], 9)
        self.assertEqual(y["leave_one_n"], 2)

    def test_each_issuer_has_one_vote(self):
        x = pd.DataFrame(dict(date=[pd.Timestamp("2019-12-23")]*5,
             issuer=list("AABCD"), side=["drop"]*3+["add"]*2, eligible=[1]*5,
             gross_bp=[1., 3., 10., 0., 0.], prior7_bp=[1.]*5, prior14_bp=[1.]*5))
        y = control.analyze(x)
        self.assertAlmostEqual(y["issuer_bp"], 6)
        self.assertAlmostEqual(y["security_bp"], 14/3)
        self.assertAlmostEqual(y["leave_one_min_bp"], 2)
        self.assertTrue(np.isnan(y["missing_tilt_bp"]))

    def test_basket_ignores_execution(self):
        x = pd.DataFrame(dict(side=["add", "drop", "drop", "drop"],
             eligible=[1, 1, 1, 0], selected=[0, 1, 0, 0], gross_bp=[3., np.nan, -2., 13.]))
        self.assertEqual(control.choose(x, "top_drop").tolist(), [False, True, False, False])
        self.assertEqual(control.choose(x, "all_drop").tolist(), [False, True, True, False])
        self.assertEqual(control.choose(x, "all_add").tolist(), [True, False, False, False])

    def test_multiple_share_classes_and_unlabeled_ticker(self):
        blob = (b"<main>Dec 10, 2021. Changes effective prior to market open on Monday, "
                b"December 20, 2021. A will be added to the Index: One (Nasdaq: AAA). "
                b"Additional securities will also be added to the index: Three (Nasdaq:CCC). "
                b"An ETF (Nasdaq: QQQ). The following will be removed from the Index: Two (BBB), "
                b"Four (Nasdaq: DDD/ EEE). About Nasdaq.</main>")
        self.assertEqual(terms(blob), (pd.Timestamp("2021-12-10"), pd.Timestamp("2021-12-20"),
                                       "AAA|CCC", "BBB|DDD|EEE"))

    def test_clock_intervals(self):
        self.assertEqual(clocks("drop", False), (3, 4, 5))
        self.assertEqual(clocks("drop", True), (4, 5, 10))
        self.assertEqual(clocks("add", False), (329, 330, 331))
        self.assertEqual(clocks("add", True), (329, 330, 335))

    def test_lagged_activity(self):
        date = pd.Timestamp("2023-12-15")
        days = FULL[FULL <= date][-21:]
        assert days[-1] == date
        names = list("BACDE")
        grid = pd.MultiIndex.from_product([days, names], names=["date", "symbol"])
        history = pd.DataFrame(dict(bars=300, dollars=20e6), index=grid)
        history.loc[(days[:5], "B"), "bars"] = 299
        history.loc[(days[:4], "C"), "bars"] = 299
        history.loc[(days[-1], "B"), "dollars"] = 1e10
        n, median = prior_liquidity(history, names, date, 300)
        self.assertEqual(n["B"], 15)
        self.assertEqual(n["C"], 16)
        self.assertTrue(np.isnan(median["B"]))
        ro = pd.DataFrame(dict(year=2023, symbol=names, side="add"))
        q = pd.DataFrame(dict(c329=10, cap330=1), index=names)
        ranks = schedule(ro, history, q, date, "add", False)
        self.assertEqual(ranks["rank"].tolist(), [0, 1, 2, 3, 4])
        q["o331"] = [5, 6, 8, 9, 15]
        pd.testing.assert_frame_equal(ranks, schedule(ro, history, q, date, "add", False))
        self.assertFalse(schedule(ro, history, q, pd.Timestamp("2023-11-24"), "add", False).eligible.any())

    def test_five_minute_volume_cap(self):
        time = pd.Index([str(i) for i in range(78)])
        frame = pd.DataFrame(dict(Datetime=time, Open=10., High=10., Low=9., Close=9.8,
                                  Volume=np.arange(100, 7900, 100)))
        z = five_minutes(frame, "ONE", time, [pd.Timestamp("2026-12-18")]).iloc[0]
        self.assertEqual((z.cap5, z.cap330, z.v10, z.v335), (1, 66, 300, 6800))
        frame = pd.concat([frame, frame.iloc[[-1]]], ignore_index=True)
        z = five_minutes(frame, "ONE", time, [pd.Timestamp("2026-12-18")]).iloc[0]
        self.assertEqual((z.bars, z.t385), (77, 390))

    def test_cohorts_and_missing_data(self):
        x = pd.DataFrame(dict(date=pd.to_datetime(["2020-12-18"]*3+["2020-12-21"]*3),
                              clock=["add"]*3+["drop"]*3, full=1, side=["add", "add", "drop"]*2,
                              gross_bp=[8., np.nan, 2., 4., 8., 7.]))
        out = cohorts(x)
        self.assertEqual(out.difference_bp.tolist(), [6., 1.])
        self.assertEqual(out.add_n.tolist(), [2, 2])
        self.assertEqual(out.add_seen.tolist(), [1, 2])
        x.loc[2, "gross_bp"] = np.nan
        self.assertTrue(np.isnan(cohorts(x).iloc[0].difference_bp))
