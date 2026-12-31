from decimal import Decimal as D
from fractions import Fraction as F
from unittest import TestCase

from audit import interest as i


class CashSnapshots(TestCase):
    def test_three_advertised_blended_rates(self):
        for nav, cash, blended in (
            (20_000, 5_000, 0),
            (80_000, 20_000, F(1456, 100000)),
            (320_000, 80_000, F(3185, 100000)),
        ):
            self.assertEqual(i.annual_usd(nav, cash, i.DEMO_RATE), blended * cash)

    def test_first_dollar_and_threshold_are_not_interest_bearing(self):
        self.assertEqual(i.annual_usd(100_000, 1, F(1, 100)), 0)
        self.assertEqual(i.annual_usd(100_000, 10_000, F(383, 10_000)), 0)
        self.assertEqual(i.annual_usd(100_000, 10_001, F(1, 100)), F(1, 100))

    def test_separate_accounts_do_not_net(self):
        cases = i.examples()["interest_in_cents_one_day_equal_total_assets"]
        self.assertEqual(set(cases.values()), {152, 202, 404})
        with self.assertRaises(ValueError):
            i.allocation([(100_000, 50_001)], i.DEMO_RATE)

    def test_posting_is_not_identical_to_continuous_quote(self):
        a = i.comparison(100_000, i.DEMO_RATE)
        self.assertEqual(a["unrounded_half_time_all_cash_usd"], 1638)
        self.assertEqual(a["unrounded_always_half_cash_usd"], 1456)
        self.assertEqual(a["unrounded_gap_bp_nav"], 18.2)
        self.assertEqual(a["rounded_gap_bp_nav"], 18.36)
        self.assertEqual(a["rounded_always_half_cash_cents"], 360 * 404)

    def test_decimal_check_on_every_reported_day_count(self):
        for row in i.examples()["scenarios"]:
            n = D(row["nav_usd"])
            rate = D(row["annual_rate_bp"]) / 10_000
            one = rate * min(n / 100_000, D(1))
            for w, days, label in ((1, 180, "half_time_all"), (2, 360, "always_half")):
                c = max(n / w - 10_000, D(0))
                cents = round(c * one / 360, 2) * 100
                self.assertEqual(row["rounded_" + label + "_cash_cents"], days * cents)

    def test_threshold_maximum_and_zero_endpoints(self):
        for n in (1000, 10000, 10001, 20000, 50000, 99999, 100000, 100001, 150000, 500000):
            for r in (0, F(1, 100), i.DEMO_RATE):
                kink = min(1, F(i.THRESHOLD, n))
                worst = i.unrounded_gap(n, kink, r)
                for q in range(101):
                    g = i.unrounded_gap(n, F(q, 100), r)
                    self.assertLessEqual(g, worst)
                    self.assertGreaterEqual(g, 0)
                    if q in (0, 100) or n <= 10000:
                        self.assertEqual(g, 0)
                self.assertLessEqual(worst / n, F(9, 100) * r)
                if n == 100000:
                    self.assertEqual(worst / n, F(9, 100) * r)

    def test_ignore_unconfirmed_tie_policy(self):
        self.assertEqual(i.cents_per_day(100_000, 10_180, F(99, 10000)), 0)
        with self.assertRaisesRegex(ValueError, "tie"):
            i.cents_per_day(100_000, 10_180, F(1, 100))
        self.assertEqual(i.cents_per_day(100_000, 10_180, F(101, 10000)), 1)

    def test_scope_and_exactness(self):
        for args in ((1, 1, -1), (10, 11, 0), (0, 0, 0), (1, -1, 0), (10, 1, 0.1), (1, True, 1)):
            with self.assertRaises(ValueError):
                i.annual_usd(*args)
        for q in (False, F(-1, 100), 0.5, 2):
            with self.assertRaises(ValueError):
                i.unrounded_gap(10_000, q, i.DEMO_RATE)
