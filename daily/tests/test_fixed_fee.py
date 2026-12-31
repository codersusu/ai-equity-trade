from decimal import Decimal as D
from decimal import localcontext
from math import prod
from unittest import TestCase

from audit import fixed_fee as f


class FixedFees(TestCase):
    def test_one_payment_depends_only_on_investable_fraction(self):
        for growth in f.reference_paths().values():
            fees = (D(100),) + (D(0),) * 9
            m = f.hurdle(1000, growth, fees)
            self.assertAlmostEqual(m**10, D(10) / 9, places=18)
            self.assertAlmostEqual(f.discounted_gap(1000, growth, fees, m), D(0), places=17)
            self.assertEqual(f.hurdle(1000, growth, [0] * 10), 1)

    def test_no_advantage_no_transfers_and_start_of_period_clock(self):
        a, b = f.forward(300, (D("1.1"), D("0.50")), (100, 110), D(1))
        self.assertIsNone(a)
        self.assertEqual(b, D(55))
        self.assertEqual(f.forward(299, [D(2)], [299], D(2)), (1, D(299)))
        self.assertEqual(f.forward(20, [D(".5"), D(".5")], [8, 8], D(1)), (2, D(6)))
        self.assertEqual(f.maximum_fee(1000, [D(2)], D("1.25")), 200)

    def test_sequence_and_budget(self):
        x, y = f.reference_paths()["bad_first"], f.reference_paths()["bad_last"]
        self.assertEqual(prod(x), prod(y))
        with localcontext() as ctx:
            ctx.prec = 48
            ceilings = [f.maximum_fee(10000, g, f.EDGE) for g in (x, y)]
            self.assertLess(*ceilings)
            for path, cap in zip((x, y), ceilings, strict=True):
                self.assertAlmostEqual(f.hurdle(10000, path, [cap] * 10), f.EDGE, places=23)
                for sgn in (-1, 1):
                    stopped, value = f.forward(10000, path, [cap + sgn] * 10, f.EDGE)
                    self.assertIsNone(stopped)
                    self.assertLess((value - 10000 * prod(path)) * sgn, 0)
                self.assertEqual(
                    f.maximum_fee(10000, path, f.EDGE) * 10, f.maximum_fee(100000, path, f.EDGE)
                )

    def test_first_and_last_deductions_do_not_have_the_same_value(self):
        self.assertGreater(f.hurdle(10, [D(2), D(2)], [1, 0]), f.hurdle(10, [D(2), D(2)], [0, 1]))
        self.assertEqual(f.hurdle(2, [D(1)], [1]), 2)
        with self.assertRaisesRegex(ValueError, "no investable"):
            f.hurdle(10, [D(1)], [10])

    def test_invalid_factors_fees_or_time_range_are_rejected(self):
        for growth, fees in [([1], []), ([], []), ([0], [1]), ([1], [-1])]:
            with self.assertRaises(ValueError):
                f.hurdle(1000, growth, fees)
        with self.assertRaises(ValueError):
            f.maximum_fee(1000, [1], D("0.99"))
