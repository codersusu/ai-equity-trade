"""Cross-check missed entries with exhaustive small populations."""
from itertools import combinations
from statistics import mean, pstdev
import unittest

from fill_bounds import Line, cost, minimum, order, random_remaining, total


class Entries(unittest.TestCase):
    def test_all_subsets_equal_finite_population_moments(self):
        for a in ([-10.], [-1., 1.], [1., 3., 3., 5., -4., 7., 8.]):
            for k in range(len(a)+1):
                all_pnl = [sum(b) for b in combinations(a, len(a)-k)]
                expected, sd = random_remaining(a, k)
                self.assertAlmostEqual(expected, mean(all_pnl))
                self.assertAlmostEqual(sd, pstdev(all_pnl))

    def test_adverse_bound_is_attainable_and_minimal(self):
        for a in ([-9., 7.], [3., 2., -2.], [3., 2., 1.], [3., 2., 0., -1.]):
            k = minimum([Line(x, 1000., 1.) for x in sorted(a, reverse=True)], sum(a))
            self.assertTrue(any(sum(b) <= 0 for b in combinations(a, len(a)-k)))
            if k:
                self.assertTrue(all(sum(b) > 0 for b in combinations(a, len(a)-k+1)))

    def test_flat_reference_price_and_no_turnover(self):
        row = dict(gross="0", pnl="-10", commission="1.75", regulatory="0.25",
                   outage_cost="0", spread="4", slip="4", group="firm",
                   gross_bp="0", net_bp="-10")
        self.assertEqual(order(row), Line(-10., 20000., 8.))
        self.assertEqual(cost(order(row)), -1.)
        self.assertIsNone(cost(total([])))

    def test_days_cluster_multiple_positions(self):
        one = [Line(10., 1000., 1.), Line(-9., 1000., 1.)]
        two = [Line(2., 400., 2.)]
        orders = sorted(one+two, key=lambda x: -x.net)
        self.assertEqual(minimum(orders, 3.), 1)
        self.assertEqual(minimum([total(two), total(one)], 3.), 2)
