"""Boundary checks for the start-date verification and the second cash calculation."""
import unittest

import pandas as pd

from replay_starts import grid, interest
from start_dates import aggregate, economics, reference, windows
from start_orders import charge, clear, one_day


class StartDateChecks(unittest.TestCase):
    def test_calendar_boundaries(self):
        dates = ["2024-12-03", "2024-12-31", "2025-01-03", "2025-02-28"]
        ranges = list(windows(dates, 2))
        self.assertEqual(ranges, [["2024-12", "2025-01"], ["2025-01", "2025-02"]])
        self.assertEqual(list(grid([d[:7] for d in dates[1:]], 2)), list(map(tuple, ranges)))
        self.assertFalse(list(grid(["2025-01"], 2)))
        with self.assertRaises(ValueError):
            list(windows(dates[:1]+dates[-1:], 2))
        with self.assertRaises(ValueError):
            list(grid(["2025-01", "2025-01"], 1))

    def test_no_return_before_opening_day(self):
        first, last = "2024-12-02", "2025-01-31"
        factors = {
            "2024-12": dict(first=first, last="2024-12-31", first_100=1.09, rest_100=1.01),
            "2025-01": dict(prior="2024-12-31", first="2025-01-02", last=last, first_100=1.02, rest_100=1.03)}
        frame = pd.DataFrame.from_dict(factors, orient="index")
        actual = reference(factors, list(factors), first, last)
        self.assertAlmostEqual(actual/100, 1.01*1.02*1.03-1)
        self.assertAlmostEqual(actual/100, interest(frame, "2024-12", "2025-01"))
        self.assertAlmostEqual(interest(frame, "2025-01", "2025-01"), .03)

    def test_strict_comparisons_and_ties(self):
        rows = [dict(window="test", rule="K", scenario="base", months=12,
                     start=t, fresh_pct=f, carried_pct=c, cash_pct=1., unresolved=u)
                for t, f, c, u in [("2023-02-01", 0., 0., 0), ("2023-01-03", 0., 2., 1),
                                    ("2023-03-01", 1., 1., 0), ("2023-04-03", 3., 1., 0)]]
        a, = aggregate(rows)
        self.assertEqual((a["positive"], a["beat_cash"], a["uncertain"]), (2, 1, 1))
        self.assertEqual((a["worst_start"], a["changed_comparison"]), ("2023-01-03", 2))

    def test_reject_inconsistent_generated_costs(self):
        record = dict(plans=3, trades=2, missed=1, unresolved=0, gross_usd=1,
                      costs_usd=4, net_usd=-3, fresh_pct=-.01)
        economics(record)
        with self.assertRaises(ValueError):
            economics(dict(record, costs_usd=3.99))

    def test_calendar_holiday_cash_and_commission(self):
        self.assertFalse(clear("2024-10-14"))
        self.assertFalse(clear("2024-11-11"))
        self.assertFalse(clear("2018-11-12"))
        self.assertTrue(clear("2024-11-12"))
        self.assertTrue(clear("2015-10-19"))
        self.assertEqual(charge(1, 5., 5.), (.06, .08))
        self.assertEqual(charge(250, 100., 100.), (1.26, 1.83))

    def test_skip_missing_and_oversized_orders(self):
        r = dict(reference=10., cap=600, symbol="T", base_buy=10., base_sell=10.,
                 base_sold=384, late_buy=10., late_sell=10., late_sold=390)
        for stress in (True, False):
            p, q, gross, fills, unknown = one_day([r], 3000, 3, stress, {})
            self.assertEqual((gross, fills, unknown), (0., 1, int(stress)))
            self.assertGreater(p, 900.)
            self.assertLess(q, 900.)
            self.assertLess(p, 1000.)
        x = one_day([dict(r, base_buy=12.), dict(r, base_buy=None), dict(r, cap=0)], 3000, 3, False, {})
        self.assertEqual(x, (0., 0., 0., 0, 0))

    def test_restore_seats_and_no_sale_from_unfilled(self):
        r = dict(reference=100., cap=1, symbol="SPY", base_buy=100., base_sell=99., base_sold=380)
        p, q, g, n, u = one_day([r, dict(r, symbol="A", cap=0)], 30000, 3, False, {"SPY": (1, 3)})
        self.assertEqual((g, n, u), (-1., 1, 0))
        self.assertAlmostEqual(p, 101.02)
        # 1% of the sale price rounds up to $0.99, plus three one-cent fees.
        self.assertAlmostEqual(q, 99*.9999-1.02)
