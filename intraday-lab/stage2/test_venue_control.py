"""Synthetic diagnostics for the limited four-facility time comparison."""
import unittest

import numpy as np
import pandas as pd

from venue_control import compare, observe, summarize


class PriorWeekdays(unittest.TestCase):
    def one(self):
        day = pd.Timestamp("2026-04-30")
        orders = pd.DataFrame([dict(date=day, rule="M.QQQ", symbol="QQQ",
                                    gross_bp=100., net_bp=95., stress_bp=90.)])
        flags, marks = {"M": {}}, {}
        for i in [0, 1, 2, 4]:
            d = day-pd.Timedelta(weeks=i)
            flags["M"][d] = "triggered" if i in (0, 4) else "quiet"
            for symbol, move in [("QQQ", 1.+i*.25), ("SPY", .5-i*.1)]:
                marks[d, symbol, 5] = 100
                marks[d, symbol, 385] = 100+move
        return orders, flags, marks

    def test_calendar_and_endpoints(self):
        orders, flags, marks = self.one()
        obs = observe(orders, flags, marks)
        self.assertEqual(list(obs.state), ["signal", "quiet", "quiet", "closed", "triggered"])
        got = compare(orders, obs)
        self.assertEqual(got.iloc[0].references, 2)
        self.assertAlmostEqual(got.iloc[0].net_timing_bp, -42.5)
        self.assertAlmostEqual(got.iloc[0].market_bp, 15.)
        self.assertAlmostEqual(got.iloc[0].net_adjusted_bp, -57.5)
        self.assertTrue(np.isnan(summarize(got).iloc[0].ex_best_net_bp))

    def test_holes_are_not_zero(self):
        orders, flags, marks = self.one()
        del marks[pd.Timestamp("2026-04-16"), "SPY", 385]
        obs = observe(orders, flags, marks)
        self.assertEqual(obs.iloc[2].state, "missing")
        got = compare(orders, obs)
        self.assertEqual(got.iloc[0].references, 1)
        self.assertEqual(got.iloc[0].matched, 0)
        self.assertTrue(np.isnan(got.iloc[0].net_adjusted_bp))
        self.assertEqual(summarize(got).iloc[0].unmatched_net_bp, 95.)

    def test_omit_month(self):
        orders, flags, marks = self.one()
        one = compare(orders, observe(orders, flags, marks))
        z = pd.concat([one, one, one], ignore_index=True)
        z["date"] = pd.to_datetime(["2026-04-30", "2026-05-01", "2026-05-04"])
        z["net_bp"] = [-10., 20., 60.]
        a = summarize(z)
        row = a[a.month.eq("overall")].iloc[0]
        self.assertEqual(row.ex_best_net_bp, 5.)
        self.assertEqual(row.omit_month_min_net_bp, -10.)
        self.assertEqual(row.omit_month_max_net_bp, 40.)
