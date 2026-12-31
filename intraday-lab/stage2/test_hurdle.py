"""Independent toy dates and cash bills. No downloads or historical return data."""
import unittest

import numpy as np
import pandas as pd

from cash_hurdle import accrual, roll


class CarryTests(unittest.TestCase):
    def test_strictly_prior_and_weekend(self):
        dates = pd.to_datetime(["2024-01-05", "2024-01-08", "2024-01-09"])
        rates = pd.Series([3.65, 7.30, 36.5, 73.],
                          index=pd.to_datetime(["2024-01-04", "2024-01-05",
                                                "2024-01-08", "2024-01-09"]))
        actual = accrual(dates, rates)
        np.testing.assert_array_equal(actual[0], np.ones(3))
        # Friday night uses Thursday, Saturday and Sunday use Friday.
        # Monday night still uses Friday. The jump on Monday is not available.
        np.testing.assert_allclose(actual[100], [1., 1.0001*1.0002**2, 1.0002], atol=1e-14, rtol=0.)
        np.testing.assert_allclose(actual[50], [1., 1.00005*1.0001**2, 1.0001], atol=1e-14, rtol=0.)

    def test_skip_missing_and_refuse_no_prior(self):
        dates = pd.to_datetime(["2024-01-01", "2024-01-02", "2024-01-03"])
        with self.assertRaises(ValueError):
            accrual(dates, pd.Series([1., 2., 3.], index=dates))
        q = pd.Series([3.65, np.nan, 7.3],
                      index=pd.to_datetime(["2023-12-29", "2024-01-01", "2024-01-02"]))
        np.testing.assert_allclose(accrual(dates, q)[100], [1., 1.0001, 1.0001], atol=1e-14, rtol=0.)
        with self.assertRaises(ValueError):
            accrual(dates[::-1], q)
        with self.assertRaises(ValueError):
            accrual(dates, pd.concat([q, q]))

    def test_first_close_reduces_subsequent_earnings(self):
        a, b = roll([[.1, 0.], [0., -.2], [.4, .1]], [1., 1.1, 1.], 100., [True, False, True])
        np.testing.assert_allclose(a, [110*1.1*1.4, 100*1.1*.8*1.1])
        np.testing.assert_allclose(b, [1.1*1.4+1, 1.1*.8*1.1+1])
        np.testing.assert_allclose(a-b*20, [(110-20)*1.1*1.4-20, (100-20)*1.1*.8*1.1-20])
        np.testing.assert_allclose(a-b*((a-105)/b), [105., 105.], atol=1e-10, rtol=0.)

    def test_exhaustion_cannot_recover(self):
        a, b = roll([[0.], [1.], [1.]], [1., 1., 1.], 98., [True, False, True])
        self.assertLess(float(a[0]-99*b[0]), 0.)
        self.assertLess(float(a[0]/b[0]), 98.)
        with self.assertRaises(ValueError):
            roll([[-1.]], [1.], 100., [True])
        with self.assertRaises(ValueError):
            roll([[0.]], [1.], 100., [False])
        with self.assertRaises(ValueError):
            roll([[np.nan]], [1.], 100., [True])
