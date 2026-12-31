import unittest
from datetime import date
from decimal import Decimal as D
from itertools import pairwise

from audit import auction_access as size
from audit.affordability import cash_needed, quantity_at_cap


class LotAndTickTests(unittest.TestCase):
    def test_round_lot_is_not_a_minimum(self):
        cases = [
            (0, "zero"),
            (1, "odd"),
            (99, "odd"),
            (100, "round"),
            (101, "mixed"),
            (200, "round"),
        ]
        for n, label in cases:
            self.assertEqual(size.lot(n), label)
        for n in (-1, True, 0.5):
            with self.assertRaises(ValueError):
                size.lot(n)

    def test_legacy_grid_does_not_round_to_a_cent(self):
        tick = D("0.015625")
        self.assertEqual(size.floor_to(D("117.044"), tick), D("117.03125"))
        self.assertEqual(size.proximity(D("117.0312"), tick), D("0.00005"))
        self.assertEqual(size.proximity(D("117.0313"), tick), D("0.00005"))
        self.assertEqual(size.proximity(D("117.0314"), tick), D("0.00015"))
        with self.assertRaises(ValueError):
            size.floor_to(D(2), D(0))

    def test_budget_feasibility_and_maximality(self):
        for cap in (D(2), D(40), D("149.8125"), D("50.015625")):
            for n in (1, 99, 100, 101, 200, 201):
                budget = cash_needed(n, cap)
                self.assertEqual(quantity_at_cap(cap, budget), n)
                self.assertEqual(quantity_at_cap(cap, budget - D("0.000001")), n - 1)
        with self.assertRaises(ValueError):
            quantity_at_cap(D(0), 100)

    def test_floor_loss_is_in_points_of_original_budget(self):
        out = size.pct_report([D(20)], 1000, 50)
        self.assertEqual(out["odd"], 1)
        self.assertEqual(out["median_pct_pt_lost_to_100_floor"], "48.0000")
        out = size.pct_report([D(20)], 10000, 100)
        self.assertEqual(out["mixed"], 1)
        self.assertEqual(out["median_pct_pt_lost_to_100_floor"], "17.8000")
        out = size.pct_report([D(1000)], 1000, 100)
        self.assertEqual(out["zero"], 1)
        self.assertEqual(out["median_reference_pct"], "0.0000")

    def test_reference_survives_unknown_opening(self):
        days = [date(2019, 1, i) for i in [2, 3, 4]]
        sample = list(pairwise(days))
        reports = {days[0]: (D(8), D(10)), days[2]: (D(3), D(17))}
        out = size.panel(sample, reports)
        self.assertEqual(out["potential_sessions"], 2)
        self.assertEqual(out["missing_prior_close"], 1)
        self.assertEqual(out["missing_bar_for_potential_session"], 1)
        self.assertEqual(out["by_usd_and_target_pct"]["1000"]["100"]["odd"], 1)
        reports[days[2]] = (D(999999), D(888888))
        self.assertEqual(out, size.panel(sample, reports))

    def test_phase_counts_use_close_not_order_date(self):
        d = [date(2000, 8, 25), date(2000, 8, 28), date(2001, 1, 26), date(2001, 1, 29)]
        summary = size.precision(list(zip(d, map(D, ["12.25", "12.0312", "12.0314", "12.98"]))))
        self.assertEqual(summary["amex_phase_in"]["references"], 2)
        self.assertEqual(summary["amex_phase_in"]["near_64th_including_exact"], 1)
        self.assertEqual(summary["before_amex_phase_in"]["exact_64th"], 1)
        self.assertEqual(summary["after_amex_equity_conversion"]["exact_cent"], 1)
