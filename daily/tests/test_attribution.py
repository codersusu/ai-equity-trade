from fractions import Fraction as F
from math import exp, log, sqrt
from unittest import TestCase

from audit import attribution as a


class OwnershipTests(TestCase):
    def test_receivable_is_fixed_after_cutoff(self):
        x = a.ex_date(100, 2, 2, 49, 51)
        self.assertEqual(x["incumbent_first"], 1)
        self.assertEqual(x["incumbent_second"], F(104, 100))
        self.assertEqual(x["new_buyer_second"], F(51, 49))
        self.assertEqual(x["error_bp_if_receivable_moves_like_shares"], F(400, 49))
        y = a.ex_date(100, 2, 2, 50, 51)
        self.assertEqual(y["incumbent_first"], F(102, 100))
        self.assertEqual(y["incumbent_second"], F(104, 102))
        self.assertEqual(y["whole"], x["whole"])

    def test_both_decompositions_reconcile_but_offer_different_intervals(self):
        for split in (2, 1, F(1, 5)):
            for boundary in (F(2301, 50), 50, 51):
                for cash in (0, 3):
                    x = a.ex_date(100, split, cash, boundary, 50)
                    self.assertEqual(x["incumbent_first"] * x["incumbent_second"], x["whole"])
                    self.assertEqual(
                        x["residual_first_given_stock_only_second"] * x["new_buyer_second"],
                        x["whole"],
                    )
                    self.assertEqual(
                        x["error_bp_if_receivable_moves_like_shares"],
                        F(cash * 100) * (F(50) / boundary - 1),
                    )

    def test_refuse_missing_prices_and_rounded_floats(self):
        for row in (
            (100, 2, 2, None, 51),
            (100, 0, 0, 10, 5),
            (1, 1, -1, 1, 1),
            (True, 1, 1, 1, 1),
            (100, 2, 0.1, 49, 51),
        ):
            with self.assertRaises(ValueError):
                a.ex_date(*row)


class TimingTests(TestCase):
    def test_log_gap_extremes(self):
        for weight in (0, 1, 0.1, 0.7, 0.5):
            self.assertAlmostEqual(a.gap(weight, 1.02, 1.02), 0)
            self.assertGreaterEqual(a.gap(weight, 0.5, 1.03), -1e-15)
        self.assertAlmostEqual(a.gap(1, 0.7, 1), 0)

    def test_no_timing_but_compounding_differs(self):
        e = a.examples()["four_equal_periods"]
        self.assertAlmostEqual(e["exposure_log"], 0)
        self.assertAlmostEqual(e["timing_log"], 0)
        self.assertAlmostEqual(exp(e["mix_difference_log"]), 0.99 / (1.05 * 0.95) ** 2)

    def test_time_varying_rates_positive_or_negative_timing(self):
        pairs = [(1.13, 1.01), (0.91, 1.02)]
        for w in ([1, 0], [0, 1], [0.78, 0.31]):
            x = log(1.13 / 1.01) - log(0.91 / 1.02)
            e = a.decompose([(z, c, s) for (z, c), s in zip(pairs, w)], 0.66)
            self.assertAlmostEqual(e["timing_log"], (w[0] - w[1]) * x / 2)
            self.assertAlmostEqual(
                e["exposure_log"], (sum(w) / 2 - 0.66) * log(1.13 * 0.91 / 1.01 / 1.02)
            )

    def test_independent_null_by_enumeration(self):
        p = 0.65
        e = a.independent_switch(p, 0.15)
        u = 0.15 / sqrt(12)
        v = (
            sum(
                prob * log((1 + s * r) / (1 + p * r))
                for s, prob in ((1, p), (0, 1 - p))
                for r in (-u, u)
            )
            / 2
        )
        self.assertAlmostEqual(e["log_bp_switch_minus_equal_exposure_per_year"], 12 * 10000 * v)
        self.assertAlmostEqual(e["switch_annual_sd"] ** 2, p * 0.15**2)
        self.assertAlmostEqual(e["fixed_annual_sd"] ** 2, (p * 0.15) ** 2)

    def test_splitting_an_interval_carries_drift_in_both_accounts(self):
        joint = a.decompose([(1.3 * 0.8, 1, 0.8)], 0.5)
        dynamic = 0.8 * 1.3 / (0.8 * 1.3 + 0.2)
        control = 0.5 * 1.3 / (0.5 * 1.3 + 0.5)
        split = a.paired([(1.3, 1, 0.8, 0.5), (0.8, 1, dynamic, control)])
        self.assertAlmostEqual(joint["total_relative_log"], split["total_relative_log"])
        self.assertNotAlmostEqual(joint["timing_log"], split["timing_log"])
        reset = a.decompose([(1.3, 1, 0.8), (0.8, 1, dynamic)], 0.5)
        self.assertNotAlmostEqual(joint["total_relative_log"], reset["total_relative_log"])

    def test_no_imputation_at_total_loss_or_leverage(self):
        for rows in ([], [(0, 1, 0.5)], [(1, 0, 1)], [(1, 1, 1.01)], [(1, float("nan"), 0)]):
            with self.assertRaises(ValueError):
                a.decompose(rows, 0.5)
        for p, sigma in ((1, 0.1), (0, 0.1), (0.5, 0), (0.5, 4)):
            with self.assertRaises(ValueError):
                a.independent_switch(p, sigma)
