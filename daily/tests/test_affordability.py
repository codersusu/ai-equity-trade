from decimal import Decimal as D
from unittest import TestCase

from audit import affordability as sizing


class SizingTests(TestCase):
    def test_limit_rounds_down(self):
        self.assertEqual(sizing.limit(D("200.49")), D("204.49"))
        self.assertEqual(sizing.limit(D("200.50")), D("204.51"))
        with self.assertRaises(ValueError):
            sizing.limit(D(0))

    def test_include_all_fees_at_limit_then_floor(self):
        ref = D(100)
        one = sizing.cash_needed(1, D(102))
        self.assertEqual(one, D("103.051"))
        self.assertEqual(sizing.quantity(ref, one - D("0.001")), 0)
        self.assertEqual(sizing.quantity(ref, one), 1)
        self.assertEqual(sizing.quantity(ref, D(0)), 0)
        with self.assertRaises(ValueError):
            sizing.quantity(ref, D(-1))

    def test_maximal_robust_integer(self):
        for price in map(D, ("3.01", "49.99", "100", "330.03", "905.21", "3000")):
            cap = sizing.limit(price)
            for funds in (100, 500, 1000, 10_000, 100_000):
                q = sizing.quantity(price, D(funds))
                self.assertLessEqual(sizing.cash_needed(q, cap), funds)
                self.assertGreater(sizing.cash_needed(q + 1, cap), funds)

    def test_relative_to_whole_account(self):
        grid = sizing.grid([D(280), D(320)], 1000, 50)
        self.assertEqual(
            grid["reference_notional_pct_of_capital_min_median_max"],
            ["28.0000", "30.0000", "32.0000"],
        )
        self.assertEqual(grid["shares_min_max"], [1, 1])

    def test_limit_touch_is_not_a_confirmed_execution(self):
        result = sizing.gap_summary([(D(100), D(x)) for x in ("98", "98.01", "102.00", "102.01")])
        self.assertEqual(
            result, {"pairs": 4, "above_limit": 1, "at_limit": 1, "at_least_two_pct_lower": 1}
        )

    def test_median_computed_after_sizing_each_snapshot(self):
        stats = sizing.grid([D(205), D(252), D(360)], 1000, 100)
        self.assertEqual(
            stats["reference_notional_pct_of_capital_min_median_max"],
            ["72.0000", "75.6000", "82.0000"],
        )
