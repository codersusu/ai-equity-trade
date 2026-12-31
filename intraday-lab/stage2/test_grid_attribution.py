"""Small executable examples for data-support attribution."""
import unittest
import numpy as np
import pandas as pd

from grid_attribution import REASONS, classify, previous


class GridTests(unittest.TestCase):
    def test_histories_do_not_require_twenty_perfect_days(self):
        observations = np.tile(np.arange(20, dtype=float), (3, 1))
        observations[1, :4] = np.nan
        observations[2, :5] = np.nan
        med, count = previous(observations)
        np.testing.assert_array_equal(count, [20, 16, 15])
        np.testing.assert_allclose(med, [9.5, 11.5, np.nan])

    def test_several_failures_and_top_three(self):
        # The fourth qualifying name in a liquid pool is not a failure
        # of its own opening data. A non-member only competes in some pools.
        z = pd.DataFrame(dict(symbol=list("ABCDE"), member=[True]*3+[False]*2,
                  date=pd.Timestamp("2025-03-03"), rule="X.sec", rank1=[1, 2, 0, 3, 0],
                  rank5=[1, 0, 2, 4, 3], band1="regular", band5="regular",
                  days5=[20, 14, 20, 20, 20], starts5=[20, 8, 20, 20, 20], ready5=True,
                  opening5=True, relative5=[True, False, True, True, True], direction5=True))
        z.loc[1, "band5"] = "unknown"
        x = classify(z, 1, "original").set_index("symbol")
        self.assertSetEqual(set(x.index), {"A", "B", "D"})
        self.assertEqual(x.at["D", "reason_grid"], "rank")
        self.assertEqual(x.at["B", "reason_grid"], "daily_history")
        self.assertTrue(x.at["B", "opening_history"])
        self.assertEqual(classify(z, 1, "outside").reason_grid.to_list(), ["common"])
        self.assertEqual(list(x[list(REASONS)].sum(axis=1)), [1, 2, 1])
