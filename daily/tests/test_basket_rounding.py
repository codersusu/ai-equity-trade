from fractions import Fraction as F
from itertools import combinations
from unittest import TestCase

from audit import basket_rounding as r

HALF_MORE = F(3, 2)


class PooledTests(TestCase):
    def test_strict_protection_and_no_affordable_slot(self):
        p = [F(120), F(120)]
        row = r.scenario(p, 200, F(1))
        self.assertEqual(row["slots_with_units"], 0)
        self.assertIsNone(row["effective_names"])
        self.assertIsNone(row["cost_bp_marked_units"])
        self.assertEqual(row["total_variation_pct"], 100)

    def test_filing_rank_breaks_exact_tie(self):
        p = [F(120), F(120)]
        self.assertEqual(r.allocation(p, 200, HALF_MORE), [1, 0])
        x = r.scenario(p, 200, HALF_MORE)
        self.assertEqual(x["total_variation_pct"], 50)
        self.assertEqual(x["notional_pct"], 60)
        self.assertEqual(x["above_target"], 1)
        self.assertEqual(x["cost_bp_capital"], 53)
        self.assertEqual(x["effective_names"], 1)

    def test_no_strict_gain_means_no_extra_unit(self):
        self.assertEqual(r.allocation([F(200, 3), F(350)], 200, HALF_MORE), [1, 0])

    def test_one_order_per_slot(self):
        p = [F(60), F(500)]
        self.assertEqual(r.allocation(p, 200, HALF_MORE), [2, 0])
        x = r.scenario(p, 200, HALF_MORE)
        self.assertEqual(x["cost_bp_capital"], 53)

    def test_breadth_bound_need_not_be_achieved_by_heuristic(self):
        p = [F(43), F(110), F(110)]
        x = r.scenario(p, 300, HALF_MORE)
        self.assertEqual(x["breadth_bound"], 3)
        self.assertEqual(x["slots_with_units"], 2)

    def test_breadth_and_minimum_cents_by_exhaustion(self):
        p = [F("1.11"), F("20.44"), F("25.10"), F("80.13"), F("155")]
        for m in r.MULTIPLES:
            for total in (100, 200, 300, 1000):
                result = r.capacity(p, total, m)

                def feasible(items, total=total, m=m):
                    amounts = [r.b.need(1, price, r.MODE) for price in items]
                    return sum(amounts) <= total and max(amounts, default=0) <= m * total / len(p)

                n = max(
                    k for k in range(len(p) + 1) if any(feasible(s) for s in combinations(p, k))
                )
                self.assertEqual(result["breadth_bound"], n)
                c = result["minimum_all_cents"]
                for cents, want in ((c - 1, len(p) - 1), (c, len(p))):
                    obs = r.capacity(p, F(cents, 100), m)
                    self.assertEqual(obs["breadth_bound"], want)

    def test_reject_inexact_prices_and_unregistered_multiples(self):
        for args in (
            ([100.0], 100, F(1)),
            ([F(10)], 100, F(5)),
            ([], 100, F(1)),
            ([F(10)], False, F(1)),
        ):
            with self.assertRaises(ValueError):
                r.allocation(*args)
